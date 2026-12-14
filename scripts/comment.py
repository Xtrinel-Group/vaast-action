#!/usr/bin/env python3
"""Post the scan summary on the pull request, or update the one already there.

Env (all set by action.yml from contexts and step outputs): GITHUB_TOKEN,
API_URL, REPO, PR_NUMBER, HEAD_SHA, RUN_URL, REPORT_DIR, SCAN_EXIT.

There's at most one VAAST comment per pull request: the first comment by
github-actions[bot] that starts with the marker. Comments by anyone else are
never touched, even if they start with the marker.

This step never changes the job's result. Any problem talking to GitHub
(a read-only token on a fork pull request, missing pull-requests: write, an
outage) is a warning, and the script exits 0. The scan step already decided
whether the job passes.
"""

import json
import os
import re
import sys
import urllib.error
import urllib.request

MARKER = "<!-- vaast-pipelines -->"
BOT = "github-actions[bot]"
# GitHub's limit for a comment body is 65536 characters. vaast keeps its
# comment under 60000, so this only trips on a file vaast didn't write.
MAX_BODY = 65000
PER_PAGE = 100
MAX_PAGES = 50
TIMEOUT = 30


class GitHubError(Exception):
    def __init__(self, status):
        super().__init__(status)
        self.status = status


class NoRedirect(urllib.request.HTTPRedirectHandler):
    # urllib would resend the Authorization header to wherever a redirect
    # points. GitHub's API doesn't redirect these calls, so I refuse.
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise GitHubError(code)


OPENER = urllib.request.build_opener(NoRedirect)


def warn(msg):
    print(f"::warning title=VAAST::{msg}")


def api(method, path, token, base, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(base + path, data=data, method=method)
    req.add_header("Authorization", f"Bearer {token}")
    req.add_header("Accept", "application/vnd.github+json")
    req.add_header("X-GitHub-Api-Version", "2022-11-28")
    if data is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with OPENER.open(req, timeout=TIMEOUT) as resp:
            return json.loads(resp.read() or b"null")
    except urllib.error.HTTPError as e:
        raise GitHubError(e.code) from None
    except (urllib.error.URLError, OSError, ValueError):
        raise GitHubError(None) from None


def find_ours(token, base, repo, pr):
    for page in range(1, MAX_PAGES + 1):
        comments = api("GET", f"/repos/{repo}/issues/{pr}/comments?per_page={PER_PAGE}&page={page}", token, base)
        if not isinstance(comments, list):
            raise GitHubError(None)
        for c in comments:
            user = c.get("user") or {}
            if user.get("login") == BOT and user.get("type") == "Bot" and str(c.get("body", "")).startswith(MARKER):
                return c["id"]
        if len(comments) < PER_PAGE:
            return None
    return None


def footer(head_sha, run_url, scan_exit):
    lines = []
    if scan_exit not in ("0", "1"):
        lines.append(f"> [!WARNING]\n> The job failed with exit code {scan_exit or 'unknown'}, so these results may be "
                     "incomplete. See the job log.\n")
    lines.append(f"<sub>Commit {head_sha[:7]} · [job log]({run_url})</sub>")
    return "\n" + "\n".join(lines) + "\n"


def no_report_body(head_sha, run_url, scan_exit):
    why = f"vaast exited with code {scan_exit}" if scan_exit else "the scan didn't run"
    return (f"{MARKER}\n## VAAST: ⚠️ No results for {head_sha[:7]}\n\n"
            f"The scan didn't produce a report ({why}). The results that were here were for an older commit, "
            f"so I've removed them. See the [job log]({run_url}).\n")


def main():
    env = os.environ
    token = env.get("GITHUB_TOKEN", "")
    base = env.get("API_URL", "").rstrip("/")
    repo = env.get("REPO", "")
    pr = env.get("PR_NUMBER", "")
    head_sha = env.get("HEAD_SHA", "")
    run_url = env.get("RUN_URL", "")
    report_dir = env.get("REPORT_DIR", "")
    scan_exit = env.get("SCAN_EXIT", "")

    # These come from GitHub's own contexts. A bad value means the step was
    # wired up wrong, and I'd rather not build URLs out of it.
    if not (token and base and re.fullmatch(r"[A-Za-z0-9-]+/[\w.-]+", repo) and not repo.endswith(("/.", "/..")) and re.fullmatch(r"[1-9][0-9]*", pr)
            and re.fullmatch(r"[0-9a-f]{40}", head_sha) and re.fullmatch(r"https?://[^\s()<>\[\]]+", run_url)
            and re.fullmatch(r"[0-9]*", scan_exit)):
        warn("Not commenting: this run is missing pull request details.")
        return 0

    report = os.path.join(report_dir, "pr-comment.md") if report_dir else ""
    body = None
    if report and os.path.isfile(report):
        with open(report, encoding="utf-8", errors="replace") as f:
            text = f.read()
        if not text.startswith(MARKER + "\n"):
            warn("Not commenting: pr-comment.md doesn't look like vaast's.")
            return 0
        body = text.rstrip("\n") + "\n" + footer(head_sha, run_url, scan_exit)
        if len(body) > MAX_BODY:
            warn("Not commenting: the summary is too long for a GitHub comment. It's in the job summary.")
            return 0

    try:
        existing = find_ours(token, base, repo, pr)
        if body is None:
            # No report: say so, but only where there's an old result to
            # replace. A failed setup with no earlier comment is in the log.
            if existing is not None:
                api("PATCH", f"/repos/{repo}/issues/comments/{existing}", token, base,
                    {"body": no_report_body(head_sha, run_url, scan_exit)})
                print("Marked the VAAST comment as out of date.")
            return 0
        if existing is None:
            api("POST", f"/repos/{repo}/issues/{pr}/comments", token, base, {"body": body})
            print("Posted the VAAST comment.")
        else:
            api("PATCH", f"/repos/{repo}/issues/comments/{existing}", token, base, {"body": body})
            print("Updated the VAAST comment.")
    except GitHubError as e:
        if e.status in (401, 403, 404):
            warn(f"Couldn't comment on the pull request (HTTP {e.status}). Fork pull requests get a read-only "
                 "token; on your own branches, give the job 'pull-requests: write'. The scan result is unchanged.")
        else:
            warn(f"Couldn't comment on the pull request (GitHub API {'HTTP ' + str(e.status) if e.status else 'unreachable'}). "
                 "The scan result is unchanged.")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:  # noqa: BLE001 - a bug here must not flip the scan's result
        warn(f"Not commenting: {type(e).__name__} in the comment step. The scan result is unchanged.")
        sys.exit(0)
