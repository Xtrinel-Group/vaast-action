"""The release workflow and .github/scripts/release.sh."""

import json
import os
import shutil
import subprocess
import sys

import pytest
import yaml
from conftest import ROOT

REPO = "acme/vaast-action"
OLD = "1" * 40
OTHER = "2" * 40
DEFAULT_VERSION = yaml.safe_load((ROOT / "action.yml").read_text())["inputs"]["version"]["default"]
WORKFLOW = yaml.safe_load((ROOT / ".github" / "workflows" / "release.yml").read_text())


def git(cwd, *args):
    return subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture()
def checkout(tmp_path):
    """A checkout of the tagged commit, with the files the script looks at."""
    co = tmp_path / "co"
    (co / "versions").mkdir(parents=True)
    (co / "keys").mkdir()
    shutil.copy(ROOT / "action.yml", co / "action.yml")
    (co / "versions" / f"{DEFAULT_VERSION}.json").write_text("{}")
    (co / "keys" / "vaast-cli-release.pub").write_text("key")
    git(co, "init", "-q")
    git(co, "add", ".")
    git(co, "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q", "-m", "x")
    return co


def checks(conclusion="success", **overrides):
    out = {}
    for name in ("lint", "unit", "action"):
        c = overrides.get(name, conclusion)
        runs = c if isinstance(c, list) else [{"app": {"slug": "github-actions"}, "conclusion": c}]
        out[name] = {"check_runs": runs}
    return out


def state_for(sha, tag="v1.2.3", major="v1", on_main="ahead", v1=None, check=None, v1_compare="ahead"):
    s = {
        f"GET repos/{REPO}/commits/refs/tags/{tag}": {"sha": sha},
        f"GET repos/{REPO}/compare/{sha}...main": {"status": on_main},
        f"GET repos/{REPO}/git/matching-refs/tags/{major}": v1 if v1 is not None else [],
        f"POST repos/{REPO}/git/refs": {},
        f"PATCH repos/{REPO}/git/refs/tags/{major}": {},
    }
    for name, data in (check or checks()).items():
        s[f"GET repos/{REPO}/commits/{sha}/check-runs?check_name={name}&filter=latest"] = data
    if v1:
        for r in v1:
            s[f"GET repos/{REPO}/compare/{r['object']['sha']}...{sha}"] = {"status": v1_compare}
    return s


def ref(name, sha, kind="commit"):
    return {"ref": f"refs/tags/{name}", "object": {"type": kind, "sha": sha}}


def release(tmp_path, checkout, state, **env):
    fake = tmp_path / "bin"
    fake.mkdir(exist_ok=True)
    gh = fake / "gh"
    gh.write_text(f"#!/bin/sh\nexec {sys.executable} -I {ROOT / 'tests' / 'fake_gh.py'} \"$@\"\n")
    gh.chmod(0o755)
    (tmp_path / "state.json").write_text(json.dumps(state))
    log = tmp_path / "gh.log"
    log.write_text("")
    e = {"PATH": f"{fake}:{os.environ['PATH']}", "HOME": os.environ.get("HOME", "/tmp"),
         "FAKE_GH_STATE": str(tmp_path / "state.json"), "FAKE_GH_LOG": str(log),
         "TAG": "v1.2.3", "PRERELEASE": "false", "REPO": REPO, "GH_TOKEN": "t",
         "GITHUB_STEP_SUMMARY": str(tmp_path / "summary")}
    e.update(env)
    p = subprocess.run(["bash", str(ROOT / ".github" / "scripts" / "release.sh")], env=e, cwd=checkout,
                       capture_output=True, text=True)
    calls = [json.loads(line) for line in log.read_text().splitlines()]
    writes = [c for c in calls if "-X" in c]
    return p, writes


def test_first_release_creates_the_major_tag(tmp_path, checkout):
    sha = git(checkout, "rev-parse", "HEAD")
    p, writes = release(tmp_path, checkout, state_for(sha))
    assert p.returncode == 0, p.stdout + p.stderr
    assert writes == [["api", "-X", "POST", f"repos/{REPO}/git/refs", "-f", "ref=refs/tags/v1", "-f", f"sha={sha}"]]
    assert f"`v1` now points at `v1.2.3` ({sha})" in (tmp_path / "summary").read_text()


def test_moves_the_major_tag_forward_without_force(tmp_path, checkout):
    sha = git(checkout, "rev-parse", "HEAD")
    p, writes = release(tmp_path, checkout, state_for(sha, v1=[ref("v1", OLD)]))
    assert p.returncode == 0, p.stdout + p.stderr
    assert writes == [["api", "-X", "PATCH", f"repos/{REPO}/git/refs/tags/v1", "-f", f"sha={sha}", "-F",
                       "force=false"]]
    assert f"Moved v1 from {OLD} to {sha}" in p.stdout


def test_prefix_matches_dont_count_as_the_major_tag(tmp_path, checkout):
    # matching-refs/tags/v1 also returns v1.2.3 and v10.
    sha = git(checkout, "rev-parse", "HEAD")
    p, writes = release(tmp_path, checkout, state_for(sha, v1=[ref("v1.0.0", OLD), ref("v10", OTHER)]))
    assert p.returncode == 0, p.stdout + p.stderr
    assert [w[2] for w in writes] == ["POST"]


def test_already_there_is_a_no_op(tmp_path, checkout):
    sha = git(checkout, "rev-parse", "HEAD")
    p, writes = release(tmp_path, checkout, state_for(sha, v1=[ref("v1", OLD)], v1_compare="identical"))
    assert p.returncode == 0 and writes == []


@pytest.mark.parametrize("status", ["behind", "diverged"])
def test_never_moves_the_major_tag_backwards_or_sideways(tmp_path, checkout, status):
    sha = git(checkout, "rev-parse", "HEAD")
    p, writes = release(tmp_path, checkout, state_for(sha, v1=[ref("v1", OLD)], v1_compare=status))
    assert p.returncode == 1 and writes == []
    assert "refusing to move v1" in p.stdout


def test_annotated_major_tag_is_left_for_a_human(tmp_path, checkout):
    sha = git(checkout, "rev-parse", "HEAD")
    p, writes = release(tmp_path, checkout, state_for(sha, v1=[ref("v1", OLD, kind="tag")]))
    assert p.returncode == 1 and writes == []
    assert "isn't a lightweight tag" in p.stdout


def test_v2_releases_move_v2(tmp_path, checkout):
    sha = git(checkout, "rev-parse", "HEAD")
    p, writes = release(tmp_path, checkout, state_for(sha, tag="v2.0.0", major="v2"), TAG="v2.0.0")
    assert p.returncode == 0, p.stdout
    assert writes[0][-1] == f"sha={sha}" and "ref=refs/tags/v2" in writes[0]


@pytest.mark.parametrize("tag", ["1.2.3", "v1.2", "v01.2.3", "v1.02.3", "v0.1.0", "v1.2.3;id", "v1.2.3 ", "v1",
                                 "", "v1.2.3-", "v1.2.3-rc/1"])
def test_bad_tags_are_refused(tmp_path, checkout, tag):
    sha = git(checkout, "rev-parse", "HEAD")
    p, writes = release(tmp_path, checkout, state_for(sha, tag=tag), TAG=tag)
    assert p.returncode == 1 and writes == []
    assert "isn't vX.Y.Z" in p.stdout


def test_prerelease_is_checked_but_doesnt_move_the_major_tag(tmp_path, checkout):
    sha = git(checkout, "rev-parse", "HEAD")
    p, writes = release(tmp_path, checkout, state_for(sha, tag="v1.3.0-rc.1"), TAG="v1.3.0-rc.1", PRERELEASE="true")
    assert p.returncode == 0, p.stdout
    assert writes == []
    assert "v1 not moved" in p.stdout


def test_prerelease_still_needs_a_green_self_test(tmp_path, checkout):
    sha = git(checkout, "rev-parse", "HEAD")
    p, _ = release(tmp_path, checkout, state_for(sha, tag="v1.3.0-rc.1", check=checks(unit="failure")),
                   TAG="v1.3.0-rc.1", PRERELEASE="true")
    assert p.returncode == 1


@pytest.mark.parametrize("tag,pre,msg", [
    ("v1.3.0-rc.1", "false", "wasn't published as a pre-release"),
    ("v1.3.0", "true", "has no pre-release suffix"),
    ("v1.3.0", "", "PRERELEASE must be"),
])
def test_prerelease_flag_must_match_the_tag(tmp_path, checkout, tag, pre, msg):
    sha = git(checkout, "rev-parse", "HEAD")
    p, writes = release(tmp_path, checkout, state_for(sha, tag=tag), TAG=tag, PRERELEASE=pre)
    assert p.returncode == 1 and writes == [] and msg in p.stdout


@pytest.mark.parametrize("status", ["behind", "diverged"])
def test_tag_must_be_on_main(tmp_path, checkout, status):
    sha = git(checkout, "rev-parse", "HEAD")
    p, writes = release(tmp_path, checkout, state_for(sha, on_main=status))
    assert p.returncode == 1 and writes == [] and "isn't on main" in p.stdout


def test_tag_that_is_main_itself_is_fine(tmp_path, checkout):
    sha = git(checkout, "rev-parse", "HEAD")
    p, _ = release(tmp_path, checkout, state_for(sha, on_main="identical"))
    assert p.returncode == 0, p.stdout


def test_checkout_must_be_the_tagged_commit(tmp_path, checkout):
    p, writes = release(tmp_path, checkout, state_for(OTHER))
    assert p.returncode == 1 and writes == [] and "isn't the tagged commit" in p.stdout


@pytest.mark.parametrize("check", [
    checks(unit="failure"),
    checks(action="cancelled"),
    checks(lint=None),
    checks(lint=[]),
    checks(action=[{"app": {"slug": "some-other-app"}, "conclusion": "success"}]),
])
def test_self_test_must_have_passed(tmp_path, checkout, check):
    sha = git(checkout, "rev-parse", "HEAD")
    p, writes = release(tmp_path, checkout, state_for(sha, check=check))
    assert p.returncode == 1 and writes == [] and "Self-test check" in p.stdout


def test_default_cli_version_needs_a_pin(tmp_path, checkout):
    (checkout / "versions" / f"{DEFAULT_VERSION}.json").unlink()
    sha = git(checkout, "rev-parse", "HEAD")
    p, writes = release(tmp_path, checkout, state_for(sha))
    assert p.returncode == 1 and writes == []
    assert f"defaults to vaast {DEFAULT_VERSION}, but there's no versions/{DEFAULT_VERSION}.json" in p.stdout


def test_reads_the_version_input_default_not_another_one(tmp_path, checkout):
    # Every other input with a version-looking default must not be read.
    text = (checkout / "action.yml").read_text().replace(f"default: {DEFAULT_VERSION}", "default: 9.9.9")
    (checkout / "action.yml").write_text(text)
    sha = git(checkout, "rev-parse", "HEAD")
    p, _ = release(tmp_path, checkout, state_for(sha))
    assert p.returncode == 1 and "defaults to vaast 9.9.9" in p.stdout


def test_release_key_must_be_there(tmp_path, checkout):
    (checkout / "keys" / "vaast-cli-release.pub").unlink()
    sha = git(checkout, "rev-parse", "HEAD")
    p, _ = release(tmp_path, checkout, state_for(sha))
    assert p.returncode == 1 and "vaast-cli-release.pub is missing" in p.stdout


@pytest.mark.parametrize("repo", ["", "acme", "acme/x/y", "../x", "acme/x;id"])
def test_repo_must_be_owner_name(tmp_path, checkout, repo):
    sha = git(checkout, "rev-parse", "HEAD")
    p, writes = release(tmp_path, checkout, state_for(sha), REPO=repo)
    assert p.returncode == 1 and writes == []
    assert "REPO isn't owner/name" in p.stdout
    assert (tmp_path / "gh.log").read_text() == ""  # refused before any API call


def test_api_failure_stops_the_release(tmp_path, checkout):
    sha = git(checkout, "rev-parse", "HEAD")
    s = state_for(sha)
    del s[f"GET repos/{REPO}/git/matching-refs/tags/v1"]
    p, writes = release(tmp_path, checkout, s)
    assert p.returncode != 0 and writes == []


# The workflow file -------------------------------------------------------------

def test_only_runs_when_a_release_is_published():
    assert WORKFLOW[True] == {"release": {"types": ["published"]}}  # yaml reads `on:` as True


def test_permissions_are_minimal():
    assert WORKFLOW["permissions"] == {}
    job = WORKFLOW["jobs"]["release"]
    assert job["permissions"] == {"contents": "write", "checks": "read"}


def test_job_waits_for_the_release_environment():
    assert WORKFLOW["jobs"]["release"]["environment"] == "release"


def test_checkout_is_the_tag_without_credentials():
    step = WORKFLOW["jobs"]["release"]["steps"][0]
    assert step["with"] == {"ref": "${{ github.event.release.tag_name }}", "persist-credentials": False}


def test_token_only_reaches_the_script_step():
    steps = WORKFLOW["jobs"]["release"]["steps"]
    assert [s.get("name") for s in steps if "github.token" in str(s)] == ["Check the release and move the major tag"]
    assert steps[-1]["run"] == "bash .github/scripts/release.sh"


def test_releases_dont_cancel_each_other():
    assert WORKFLOW["concurrency"] == {"group": "release", "cancel-in-progress": False}


# Repo hygiene files ------------------------------------------------------------

def test_dependabot_covers_the_pinned_actions():
    cfg = yaml.safe_load((ROOT / ".github" / "dependabot.yml").read_text())
    (u,) = cfg["updates"]
    assert u["package-ecosystem"] == "github-actions" and u["directory"] == "/"
    assert u["cooldown"]["default-days"] >= 7


def test_codeowners_covers_everything():
    lines = [line.split() for line in (ROOT / ".github" / "CODEOWNERS").read_text().splitlines()
             if line.strip() and not line.startswith("#")]
    assert lines[0][0] == "*" and len(lines[0]) >= 2
    for path in ("/.github/", "/action.yml", "/keys/", "/versions/", "/scripts/"):
        assert any(entry[0] == path for entry in lines), path
