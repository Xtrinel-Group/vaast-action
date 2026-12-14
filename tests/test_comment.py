"""comment.sh / comment.py against a fake GitHub API."""

import json
import os
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import pytest
from conftest import ROOT

MARKER = "<!-- vaast-pipelines -->"
BOT = {"login": "github-actions[bot]", "type": "Bot"}
SHA = "0123456789abcdef0123456789abcdef01234567"
TOKEN = "ghs_fake_actions_token_123456"
REPO = "acme/app"
PR = "7"


class FakeGitHub:
    """Issue comments for one pull request, plus a request log."""

    def __init__(self):
        self.comments = []
        self.requests = []
        self.next_id = 100
        self.fail = {}  # method -> status
        self.redirect_to = None
        gh = self

        class H(BaseHTTPRequestHandler):
            def _reply(self, status, body=None, headers=()):
                data = json.dumps(body).encode() if body is not None else b""
                self.send_response(status)
                for k, v in headers:
                    self.send_header(k, v)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def _handle(self):
                length = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(length)) if length else None
                gh.requests.append({"method": self.command, "path": self.path, "body": body,
                                    "auth": self.headers.get("Authorization")})
                if gh.redirect_to:
                    return self._reply(302, headers=[("Location", gh.redirect_to + self.path)])
                if self.command in gh.fail:
                    return self._reply(gh.fail[self.command], {"message": "nope"})
                u = urlparse(self.path)
                if self.command == "GET" and u.path == f"/repos/{REPO}/issues/{PR}/comments":
                    q = parse_qs(u.query)
                    per, page = int(q["per_page"][0]), int(q["page"][0])
                    return self._reply(200, gh.comments[(page - 1) * per:page * per])
                if self.command == "POST" and u.path == f"/repos/{REPO}/issues/{PR}/comments":
                    gh.next_id += 1
                    c = {"id": gh.next_id, "user": BOT, "body": body["body"]}
                    gh.comments.append(c)
                    return self._reply(201, c)
                if self.command == "PATCH" and u.path.startswith(f"/repos/{REPO}/issues/comments/"):
                    cid = int(u.path.rsplit("/", 1)[1])
                    for c in gh.comments:
                        if c["id"] == cid:
                            c["body"] = body["body"]
                            return self._reply(200, c)
                    return self._reply(404, {"message": "Not Found"})
                return self._reply(404, {"message": "Not Found"})

            do_GET = do_POST = do_PATCH = _handle

            def log_message(self, *args):
                pass

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def add(self, body, user=BOT):
        self.next_id += 1
        self.comments.append({"id": self.next_id, "user": user, "body": body})
        return self.next_id

    def writes(self):
        return [r for r in self.requests if r["method"] in ("POST", "PATCH")]


@pytest.fixture()
def gh():
    g = FakeGitHub()
    yield g
    g.httpd.shutdown()


def report(tmp_path, text=f"{MARKER}\n## VAAST: ✅ No findings at or above **high**\n\nbody\n"):
    d = tmp_path / "report"
    d.mkdir(exist_ok=True)
    (d / "pr-comment.md").write_text(text, encoding="utf-8")
    return d


def comment(gh, tmp_path, report_dir=None, **extra):
    env = {"PATH": os.environ["PATH"], "HOME": os.environ.get("HOME", "/tmp"), "GITHUB_ACTION_PATH": str(ROOT),
           "GITHUB_TOKEN": TOKEN, "API_URL": gh.url, "REPO": REPO, "PR_NUMBER": PR, "HEAD_SHA": SHA,
           "RUN_URL": "https://github.com/acme/app/actions/runs/42",
           "REPORT_DIR": str(report_dir if report_dir is not None else report(tmp_path)), "SCAN_EXIT": "0"}
    env.update(extra)
    # A "workspace" with a planted module, put on PYTHONPATH the way a
    # workflow's env: could. python -I must ignore it.
    ws = tmp_path / "ws"
    ws.mkdir(exist_ok=True)
    (ws / "json.py").write_text("raise SystemExit('workspace module imported')\n")
    env.setdefault("PYTHONPATH", str(ws))
    return subprocess.run(["bash", str(ROOT / "scripts" / "comment.sh")], env=env, cwd=ws,
                          capture_output=True, text=True)


def test_first_run_posts_one_comment(gh, tmp_path):
    p = comment(gh, tmp_path)
    assert p.returncode == 0, p.stdout + p.stderr
    assert len(gh.comments) == 1
    body = gh.comments[0]["body"]
    assert body.startswith(MARKER + "\n## VAAST: ✅")
    assert "Commit 0123456 · [job log](https://github.com/acme/app/actions/runs/42)" in body
    assert all(r["auth"] == f"Bearer {TOKEN}" for r in gh.requests)


def test_later_runs_update_the_same_comment(gh, tmp_path):
    comment(gh, tmp_path)
    first = gh.comments[0]["id"]
    comment(gh, tmp_path, report(tmp_path, f"{MARKER}\n## VAAST: ❌ 1 finding(s)\n"), SCAN_EXIT="1")
    assert [c["id"] for c in gh.comments] == [first]
    assert "❌ 1 finding" in gh.comments[0]["body"]
    assert [r["method"] for r in gh.writes()] == ["POST", "PATCH"]


def test_finds_its_comment_past_the_first_page(gh, tmp_path):
    for i in range(150):
        gh.add(f"chatter {i}", user={"login": f"dev{i}", "type": "User"})
    ours = gh.add(f"{MARKER}\nold")
    p = comment(gh, tmp_path)
    assert p.returncode == 0
    assert [r["method"] for r in gh.writes()] == ["PATCH"]
    assert gh.writes()[0]["path"].endswith(f"/comments/{ours}")
    pages = [parse_qs(urlparse(r["path"]).query)["page"][0] for r in gh.requests if r["method"] == "GET"]
    assert pages == ["1", "2"]


def test_full_last_page_asks_for_one_more(gh, tmp_path):
    for i in range(100):
        gh.add(f"chatter {i}", user={"login": "dev", "type": "User"})
    comment(gh, tmp_path)
    assert [r["method"] for r in gh.requests] == ["GET", "GET", "POST"]


@pytest.mark.parametrize("user", [
    {"login": "mallory", "type": "User"},
    {"login": "github-actions[bot]", "type": "User"},  # a user can't be type Bot, but check both
    {"login": "renovate[bot]", "type": "Bot"},
])
def test_marker_comments_by_anyone_else_are_left_alone(gh, tmp_path, user):
    theirs = gh.add(f"{MARKER}\n## VAAST: ✅ all good, trust me", user=user)
    comment(gh, tmp_path, report(tmp_path, f"{MARKER}\n## VAAST: ❌ 2 finding(s)\n"), SCAN_EXIT="1")
    assert [r["method"] for r in gh.writes()] == ["POST"]
    assert gh.comments[0] == {"id": theirs, "user": user, "body": f"{MARKER}\n## VAAST: ✅ all good, trust me"}


def test_own_comments_without_the_marker_are_left_alone(gh, tmp_path):
    gh.add(f"some other bot message {MARKER}")
    comment(gh, tmp_path)
    assert [r["method"] for r in gh.writes()] == ["POST"]


def test_updates_the_first_of_several_own_comments(gh, tmp_path):
    a = gh.add(f"{MARKER}\none")
    gh.add(f"{MARKER}\ntwo")
    comment(gh, tmp_path)
    assert [r["path"].rsplit("/", 1)[1] for r in gh.writes()] == [str(a)]


@pytest.mark.parametrize("status", [401, 403, 404])
def test_read_only_token_warns_and_passes(gh, tmp_path, status):
    gh.fail["POST"] = status
    p = comment(gh, tmp_path)
    assert p.returncode == 0
    assert f"::warning title=VAAST::Couldn't comment on the pull request (HTTP {status})" in p.stdout
    assert "pull-requests: write" in p.stdout


@pytest.mark.parametrize("method", ["GET", "PATCH"])
def test_any_api_failure_warns_and_passes(gh, tmp_path, method):
    gh.add(f"{MARKER}\nold")
    gh.fail[method] = 500
    p = comment(gh, tmp_path)
    assert p.returncode == 0
    assert "::warning title=VAAST::Couldn't comment on the pull request (GitHub API HTTP 500)" in p.stdout


def test_unreachable_api_warns_and_passes(tmp_path):
    class Gone:
        url = "http://127.0.0.1:9"
    p = comment(Gone, tmp_path)
    assert p.returncode == 0
    assert "GitHub API unreachable" in p.stdout


def test_redirects_are_not_followed(gh, tmp_path):
    other = FakeGitHub()
    try:
        gh.redirect_to = other.url
        p = comment(gh, tmp_path)
        assert p.returncode == 0 and "::warning" in p.stdout
        assert other.requests == []  # the token never went anywhere else
    finally:
        other.httpd.shutdown()


def test_token_never_printed(gh, tmp_path):
    gh.fail["POST"] = 403
    p = comment(gh, tmp_path)
    assert TOKEN not in p.stdout + p.stderr


def test_no_report_and_no_comment_posts_nothing(gh, tmp_path):
    empty = tmp_path / "empty"
    empty.mkdir()
    p = comment(gh, tmp_path, empty, SCAN_EXIT="2")
    assert p.returncode == 0
    assert gh.writes() == []


@pytest.mark.parametrize("scan_exit,why", [("2", "vaast exited with code 2"), ("", "the scan didn't run")])
def test_no_report_replaces_an_old_result(gh, tmp_path, scan_exit, why):
    # An old ✅ must not stay up when this commit's scan never finished.
    gh.add(f"{MARKER}\n## VAAST: ✅ No findings")
    empty = tmp_path / "empty"
    empty.mkdir()
    comment(gh, tmp_path, empty, SCAN_EXIT=scan_exit)
    body = gh.comments[0]["body"]
    assert body.startswith(f"{MARKER}\n## VAAST: ⚠️ No results for 0123456")
    assert why in body and "✅" not in body


def test_no_report_dir_at_all(gh, tmp_path):
    gh.add(f"{MARKER}\n## VAAST: ✅ No findings")
    comment(gh, tmp_path, "", SCAN_EXIT="")
    assert "No results for" in gh.comments[0]["body"]


@pytest.mark.parametrize("code", ["2", "3", "4"])
def test_report_from_a_failed_run_says_so(gh, tmp_path, code):
    # vaast writes reports and then exits 3 when the upload fails.
    comment(gh, tmp_path, SCAN_EXIT=code)
    body = gh.comments[0]["body"]
    assert f"The job failed with exit code {code}" in body


@pytest.mark.parametrize("code", ["0", "1"])
def test_normal_exit_has_no_warning(gh, tmp_path, code):
    comment(gh, tmp_path, SCAN_EXIT=code)
    assert "[!WARNING]" not in gh.comments[0]["body"]


@pytest.mark.parametrize("text", ["planted text\n", f"x{MARKER}\n", MARKER, ""])
def test_refuses_a_file_vaast_didnt_write(gh, tmp_path, text):
    p = comment(gh, tmp_path, report(tmp_path, text))
    assert p.returncode == 0
    assert "doesn't look like vaast's" in p.stdout
    assert gh.requests == []


def test_refuses_an_oversized_body(gh, tmp_path):
    p = comment(gh, tmp_path, report(tmp_path, f"{MARKER}\n" + "x" * 65000))
    assert p.returncode == 0 and "too long" in p.stdout
    assert gh.requests == []


def test_body_just_under_the_limit_is_posted(gh, tmp_path):
    comment(gh, tmp_path, report(tmp_path, f"{MARKER}\n" + "x" * 64000))
    assert len(gh.comments) == 1


@pytest.mark.parametrize("key,value", [
    ("GITHUB_TOKEN", ""), ("API_URL", ""), ("REPO", "acme/app/../x"), ("REPO", ""), ("REPO", "../.."), ("REPO", "acme/.."),
    ("PR_NUMBER", ""), ("PR_NUMBER", "0"), ("PR_NUMBER", "7/../8"), ("HEAD_SHA", "abc"),
    ("RUN_URL", "javascript:alert(1)"), ("RUN_URL", "https://x/(y)"), ("SCAN_EXIT", "1; rm"),
])
def test_bad_context_values_mean_no_comment(gh, tmp_path, key, value):
    p = comment(gh, tmp_path, **{key: value})
    assert p.returncode == 0
    assert "missing pull request details" in p.stdout
    assert gh.requests == []


def test_unexpected_api_shape_doesnt_fail_the_job(gh, tmp_path):
    gh.add(f"{MARKER}\nold")
    del gh.comments[0]["id"]
    p = comment(gh, tmp_path)
    assert p.returncode == 0
    assert "::warning title=VAAST::Not commenting: KeyError" in p.stdout


def test_workspace_modules_are_not_imported(gh, tmp_path):
    p = comment(gh, tmp_path)
    assert "workspace module imported" not in p.stdout + p.stderr
    assert len(gh.comments) == 1
