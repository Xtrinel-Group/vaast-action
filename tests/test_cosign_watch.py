"""Tests for .github/scripts/cosign-pin-watch.sh, against a fake `gh`."""

import calendar
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / ".github" / "scripts" / "cosign-pin-watch.sh"
REPO = "acme/vaast-action"
LATEST = "GET repos/sigstore/cosign/releases/latest"
ISSUES = f"GET repos/{REPO}/issues?state=open&per_page=100"
CREATE = f"POST repos/{REPO}/issues"
NOW = calendar.timegm(time.strptime("2026-06-20T00:00:00Z", "%Y-%m-%dT%H:%M:%SZ"))


def days_ago(n):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(NOW - n * 86400))


def state(tag="v2.7.0", published=None, issues=()):
    return {
        LATEST: {"tag_name": tag, "published_at": published or days_ago(10)},
        ISSUES: list(issues),
        CREATE: {"html_url": f"https://github.com/{REPO}/issues/1"},
    }


@pytest.fixture
def checkout(tmp_path):
    d = tmp_path / "repo"
    (d / "versions").mkdir(parents=True)
    shutil.copy(ROOT / "versions" / "cosign.json", d / "versions" / "cosign.json")
    return d


def pin(checkout, version):
    path = checkout / "versions" / "cosign.json"
    data = json.loads(path.read_text())
    data["version"] = version
    path.write_text(json.dumps(data))


def watch(tmp_path, checkout, st, **env):
    fake = tmp_path / "bin"
    fake.mkdir(exist_ok=True)
    gh = fake / "gh"
    gh.write_text(f"#!/bin/sh\nexec {sys.executable} -I {ROOT / 'tests' / 'fake_gh.py'} \"$@\"\n")
    gh.chmod(0o755)
    (tmp_path / "state.json").write_text(json.dumps(st))
    log = tmp_path / "gh.log"
    log.write_text("")
    e = {"PATH": f"{fake}:{os.environ['PATH']}", "HOME": os.environ.get("HOME", "/tmp"),
         "FAKE_GH_STATE": str(tmp_path / "state.json"), "FAKE_GH_LOG": str(log),
         "REPO": REPO, "GH_TOKEN": "t", "NOW": str(NOW)}
    e.update(env)
    p = subprocess.run(["bash", str(SCRIPT)], env=e, cwd=checkout, capture_output=True, text=True)
    calls = [json.loads(line) for line in log.read_text().splitlines()]
    created = [c for c in calls if c[:3] == ["api", "-X", "POST"]]
    return p, created


def fields(call):
    out = {}
    for i, a in enumerate(call):
        if a == "-f":
            k, v = call[i + 1].split("=", 1)
            out[k] = v
    return out


def test_the_shipped_pin_is_a_plain_version():
    version = json.loads((ROOT / "versions" / "cosign.json").read_text())["version"]
    assert version.startswith("v") and all(x.isdigit() for x in version[1:].split("."))


def test_up_to_date_pin_opens_nothing(tmp_path, checkout):
    pin(checkout, "v2.7.0")
    p, created = watch(tmp_path, checkout, state(tag="v2.7.0"))
    assert p.returncode == 0, p.stderr
    assert "is current" in p.stdout
    assert created == []


def test_pin_ahead_of_latest_is_left_alone(tmp_path, checkout):
    pin(checkout, "v2.8.0")
    p, created = watch(tmp_path, checkout, state(tag="v2.7.0"))
    assert p.returncode == 0, p.stderr
    assert created == []


def test_version_compare_is_numeric_not_textual(tmp_path, checkout):
    # "v2.10.0" sorts before "v2.9.0" as text.
    pin(checkout, "v2.9.0")
    p, created = watch(tmp_path, checkout, state(tag="v2.10.0"))
    assert p.returncode == 0, p.stderr
    assert len(created) == 1
    assert fields(created[0])["title"] == "cosign pin is behind: v2.9.0 -> v2.10.0"


def test_behind_pin_opens_one_issue_with_the_steps(tmp_path, checkout):
    pin(checkout, "v2.6.6")
    p, created = watch(tmp_path, checkout, state(tag="v2.7.0", published=days_ago(10)))
    assert p.returncode == 0, p.stderr
    assert len(created) == 1
    assert created[0][3] == f"repos/{REPO}/issues"
    f = fields(created[0])
    assert f["title"] == "cosign pin is behind: v2.6.6 -> v2.7.0"
    body = f["body"]
    assert "released 10 days ago" in body
    for needle in ("versions/cosign.json", "cosign_checksums.txt", "check its signature",
                   ".github/workflows/self-test.yml", "tests/fake_release.py", "cosign/v2.7.0/",
                   "https://github.com/sigstore/cosign/releases/tag/v2.7.0"):
        assert needle in body
    assert "Opened an issue" in p.stdout


def test_release_inside_the_cooldown_waits(tmp_path, checkout):
    pin(checkout, "v2.6.6")
    p, created = watch(tmp_path, checkout, state(tag="v2.7.0", published=days_ago(6)))
    assert p.returncode == 0, p.stderr
    assert "only 6 day(s) old" in p.stdout
    assert created == []


def test_cooldown_boundary_is_seven_days(tmp_path, checkout):
    pin(checkout, "v2.6.6")
    p, created = watch(tmp_path, checkout, state(tag="v2.7.0", published=days_ago(7)))
    assert p.returncode == 0, p.stderr
    assert len(created) == 1


def test_cooldown_can_be_changed(tmp_path, checkout):
    pin(checkout, "v2.6.6")
    p, created = watch(tmp_path, checkout, state(tag="v2.7.0", published=days_ago(1)), COOLDOWN_DAYS="0")
    assert p.returncode == 0, p.stderr
    assert len(created) == 1


def test_open_issue_for_the_same_version_is_not_duplicated(tmp_path, checkout):
    pin(checkout, "v2.6.6")
    issues = [{"title": "cosign pin is behind: v2.6.6 -> v2.7.0"}]
    p, created = watch(tmp_path, checkout, state(tag="v2.7.0", issues=issues))
    assert p.returncode == 0, p.stderr
    assert "already open" in p.stdout
    assert created == []


def test_pull_request_or_other_titles_dont_count_as_the_issue(tmp_path, checkout):
    pin(checkout, "v2.6.6")
    issues = [{"title": "cosign pin is behind: v2.6.6 -> v2.7.0", "pull_request": {"url": "x"}},
              {"title": "cosign pin is behind: v2.6.6 -> v2.6.9"},
              {"title": "cosign pin is behind: v2.6.6 -> v2.7.0 (old)"}]
    p, created = watch(tmp_path, checkout, state(tag="v2.7.0", issues=issues))
    assert p.returncode == 0, p.stderr
    assert len(created) == 1


@pytest.mark.parametrize("tag", ["v2.7.0-rc.1", "2.7.0", "v2.7.0 $(touch /tmp/x)", "v2.7", ""])
def test_odd_release_tags_are_refused(tmp_path, checkout, tag):
    pin(checkout, "v2.6.6")
    p, created = watch(tmp_path, checkout, state(tag=tag))
    assert p.returncode == 1
    assert "::error title=cosign pin::" in p.stdout
    assert created == []


@pytest.mark.parametrize("published", ["yesterday", "2026-06-10", "not a date"])
def test_unreadable_publish_date_is_refused(tmp_path, checkout, published):
    pin(checkout, "v2.6.6")
    p, created = watch(tmp_path, checkout, state(published=published))
    assert p.returncode == 1
    assert "unreadable publish date" in p.stdout
    assert created == []


def test_bad_pin_version_is_refused(tmp_path, checkout):
    pin(checkout, "latest")
    p, created = watch(tmp_path, checkout, state())
    assert p.returncode == 1
    assert "isn't vX.Y.Z" in p.stdout
    assert created == []


def test_api_failure_fails_the_job(tmp_path, checkout):
    st = state()
    del st[LATEST]
    p, created = watch(tmp_path, checkout, st)
    assert p.returncode == 1
    assert "Couldn't read the latest sigstore/cosign release" in p.stdout
    assert created == []


def test_issue_list_failure_fails_without_opening_one(tmp_path, checkout):
    pin(checkout, "v2.6.6")
    st = state()
    del st[ISSUES]
    p, created = watch(tmp_path, checkout, st)
    assert p.returncode == 1
    assert created == []


def test_create_failure_fails_the_job(tmp_path, checkout):
    pin(checkout, "v2.6.6")
    st = state()
    del st[CREATE]
    p, _ = watch(tmp_path, checkout, st)
    assert p.returncode == 1
    assert "Couldn't open the issue" in p.stdout


def test_missing_repo_is_refused(tmp_path, checkout):
    p, created = watch(tmp_path, checkout, state(), REPO="")
    assert p.returncode == 1
    assert created == []


def test_workflow_is_scheduled_with_least_privilege():
    import yaml

    wf = yaml.safe_load((ROOT / ".github" / "workflows" / "cosign-pin-watch.yml").read_text())
    triggers = wf.get("on", wf.get(True))
    assert "schedule" in triggers and "workflow_dispatch" in triggers
    assert "pull_request" not in triggers and "pull_request_target" not in triggers
    assert wf["permissions"] == {}
    job = wf["jobs"]["watch"]
    assert job["permissions"] == {"contents": "read", "issues": "write"}
    steps = job["steps"]
    assert steps[0]["with"]["persist-credentials"] is False
    run = steps[-1]
    assert run["run"] == "bash .github/scripts/cosign-pin-watch.sh"
    assert "${{" not in run["run"]
