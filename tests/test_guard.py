"""guard.sh: who gets to scan, and where the token may go."""

import subprocess

import pytest
from conftest import outputs, run

BASE = "acme/app"
FORK = "someone/app"


def env_for(tmp_path, **extra):
    env = {
        "HAS_TOKEN": "true",
        "VAAST_CONFIG": "vaast.yml",
        "FORK_BEHAVIOR": "skip",
        "COMMENT": "true",
        "API_BASE": "https://api.xtrinel.com",
        "EVENT_NAME": "pull_request",
        "ACTOR": "alice",
        "PR_HEAD_SHA": "a" * 40,
        "PR_HEAD_REPO": BASE,
        "PR_BASE_REPO": BASE,
        "RUNNER_OS_NAME": "Linux",
        "RUNNER_ARCH_NAME": "X64",
        "TEST_HOOK_ACTIVE": "false",
        "GITHUB_OUTPUT": str(tmp_path / "out"),
        "GITHUB_STEP_SUMMARY": str(tmp_path / "summary"),
        "GITHUB_WORKSPACE": str(tmp_path),
    }
    env.update(extra)
    return env


def guard(tmp_path, cwd=None, **extra):
    p = run("guard.sh", env_for(tmp_path, **extra), cwd=cwd or tmp_path)
    return p, outputs(tmp_path / "out")


def test_same_repo_pr_with_token_scans(tmp_path):
    p, out = guard(tmp_path)
    assert p.returncode == 0, p.stdout
    assert out == {"skip": "false", "target": "x86_64-unknown-linux-musl", "api-base": "https://api.xtrinel.com"}


def test_arm64_maps_to_the_aarch64_build(tmp_path):
    _, out = guard(tmp_path, RUNNER_ARCH_NAME="ARM64")
    assert out["target"] == "aarch64-unknown-linux-musl"


@pytest.mark.parametrize("os_name", ["macOS", "Windows", ""])
def test_non_linux_runner_fails_clearly(tmp_path, os_name):
    p, out = guard(tmp_path, RUNNER_OS_NAME=os_name)
    assert p.returncode == 2
    assert "Linux runners only" in p.stdout
    assert out == {}


@pytest.mark.parametrize("arch", ["X86", "ARM", ""])
def test_unsupported_arch_fails(tmp_path, arch):
    p, _ = guard(tmp_path, RUNNER_ARCH_NAME=arch)
    assert p.returncode == 2


# Missing token -------------------------------------------------------------

@pytest.mark.parametrize("event", ["pull_request", "push", "schedule", "workflow_dispatch"])
def test_missing_token_in_own_repo_fails_with_exit_3(tmp_path, event):
    p, out = guard(tmp_path, HAS_TOKEN="false", EVENT_NAME=event)
    assert p.returncode == 3
    assert "No VAAST CI token" in p.stdout
    assert "skip" not in out


def test_missing_token_on_fork_pr_skips_with_a_summary(tmp_path):
    p, out = guard(tmp_path, HAS_TOKEN="false", PR_HEAD_REPO=FORK)
    assert p.returncode == 0
    assert out == {"skip": "true"}
    summary = (tmp_path / "summary").read_text()
    assert "VAAST scan skipped" in summary and "forks" in summary and "not a pass" in summary


def test_missing_token_on_dependabot_pr_skips(tmp_path):
    p, out = guard(tmp_path, HAS_TOKEN="false", ACTOR="dependabot[bot]")
    assert p.returncode == 0
    assert out == {"skip": "true"}
    assert "Dependabot" in (tmp_path / "summary").read_text()


@pytest.mark.parametrize("extra", [{"PR_HEAD_REPO": FORK}, {"ACTOR": "dependabot[bot]"}])
def test_fork_behavior_fail_fails_with_exit_3(tmp_path, extra):
    p, out = guard(tmp_path, HAS_TOKEN="false", FORK_BEHAVIOR="fail", **extra)
    assert p.returncode == 3
    assert "fork-behavior is fail" in p.stdout
    assert "skip" not in out


def test_fork_pr_with_a_token_still_scans(tmp_path):
    # Skipping is only for a missing token, never a reason to not scan.
    p, out = guard(tmp_path, PR_HEAD_REPO=FORK)
    assert p.returncode == 0
    assert out["skip"] == "false"


def test_head_repo_on_a_push_event_isnt_a_fork(tmp_path):
    p, _ = guard(tmp_path, HAS_TOKEN="false", EVENT_NAME="push", PR_HEAD_REPO=FORK)
    assert p.returncode == 3


@pytest.mark.parametrize("value", ["", "SKIP", "pass", "skip "])
def test_bad_fork_behavior_is_refused(tmp_path, value):
    p, _ = guard(tmp_path, FORK_BEHAVIOR=value)
    assert p.returncode == 2
    assert "fork-behavior" in p.stdout


# api-base ------------------------------------------------------------------

def test_api_base_trailing_slash_is_fine(tmp_path):
    _, out = guard(tmp_path, API_BASE="https://api.xtrinel.com/")
    assert out["api-base"] == "https://api.xtrinel.com"


@pytest.mark.parametrize("base", [
    "https://evil.example", "http://api.xtrinel.com", "https://api.xtrinel.com.evil.example",
    "https://api.xtrinel.com@evil.example", "https://api.xtrinel.com/v1", "", "http://127.0.0.1:8080",
])
def test_api_base_outside_the_allowlist_is_refused(tmp_path, base):
    p, out = guard(tmp_path, API_BASE=base)
    assert p.returncode == 2
    assert "api-base must be" in p.stdout
    assert out == {}


def test_api_base_is_free_only_with_the_test_hook(tmp_path):
    p, out = guard(tmp_path, API_BASE="http://127.0.0.1:8080", TEST_HOOK_ACTIVE="true")
    assert p.returncode == 0
    assert out["api-base"] == "http://127.0.0.1:8080"


def test_github_repository_env_does_not_unlock_api_base(tmp_path):
    p, _ = guard(tmp_path, API_BASE="https://evil.example", GITHUB_REPOSITORY="Xtrinel-Group/vaast-action")
    assert p.returncode == 2


def test_test_hook_still_wants_a_plain_url(tmp_path):
    p, _ = guard(tmp_path, API_BASE="https://x.example/../y", TEST_HOOK_ACTIVE="true")
    assert p.returncode == 2


# pull_request_target -------------------------------------------------------

def git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True,
                          env={"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com",
                               "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com",
                               "PATH": "/usr/bin:/bin", "HOME": str(repo)}).stdout.strip()


@pytest.fixture()
def repo(tmp_path):
    """base <- head (the PR), plus a merge commit of the two like refs/pull/N/merge."""
    r = tmp_path / "ws"
    r.mkdir()
    git(r, "init", "-q", "-b", "main")
    git(r, "commit", "-q", "--allow-empty", "-m", "base")
    base = git(r, "rev-parse", "HEAD")
    git(r, "checkout", "-q", "-b", "pr")
    git(r, "commit", "-q", "--allow-empty", "-m", "pr")
    head = git(r, "rev-parse", "HEAD")
    git(r, "checkout", "-q", "main")
    git(r, "commit", "-q", "--allow-empty", "-m", "main moved on")
    main = git(r, "rev-parse", "HEAD")
    git(r, "merge", "-q", "--no-ff", "-m", "merge", "pr")
    merge = git(r, "rev-parse", "HEAD")
    return {"dir": r, "base": base, "head": head, "main": main, "merge": merge}


def prt(tmp_path, repo, checkout, **extra):
    git(repo["dir"], "checkout", "-q", "--detach", checkout)
    return guard(tmp_path, cwd=repo["dir"], EVENT_NAME="pull_request_target", PR_HEAD_SHA=repo["head"],
                 GITHUB_WORKSPACE=str(repo["dir"]), **extra)


def test_prt_with_the_pr_head_checked_out_is_refused(tmp_path, repo):
    p, out = prt(tmp_path, repo, repo["head"])
    assert p.returncode == 2
    assert "pull request's code checked out" in p.stdout
    assert out == {}


def test_prt_with_the_merge_ref_checked_out_is_refused(tmp_path, repo):
    p, _ = prt(tmp_path, repo, repo["merge"])
    assert p.returncode == 2
    assert "pull request's code checked out" in p.stdout


def test_prt_with_the_base_checked_out_scans(tmp_path, repo):
    p, out = prt(tmp_path, repo, repo["main"])
    assert p.returncode == 0, p.stdout
    assert out["skip"] == "false"


def test_prt_compares_the_real_commit_not_the_inputs(tmp_path, repo):
    # The workflow can't talk its way past this: only what git says is
    # checked out counts, whatever ref or input the job used.
    p, _ = prt(tmp_path, repo, repo["head"], VAAST_CONFIG="vaast.yml", PR_HEAD_REPO=BASE)
    assert p.returncode == 2


def test_prt_checks_the_config_directory_too(tmp_path, repo):
    # Base in the workspace, PR head checked out into a subdirectory that
    # holds the config.
    git(repo["dir"], "checkout", "-q", "--detach", repo["main"])
    sub = tmp_path / "ws" / "pr-code"
    subprocess.run(["git", "clone", "-q", str(repo["dir"]), str(sub)], check=True, capture_output=True)
    git(sub, "checkout", "-q", "--detach", repo["head"])
    p, _ = guard(tmp_path, cwd=repo["dir"], EVENT_NAME="pull_request_target", PR_HEAD_SHA=repo["head"],
                 GITHUB_WORKSPACE=str(repo["dir"]), VAAST_CONFIG="pr-code/vaast.yml")
    assert p.returncode == 2


def test_prt_without_a_git_checkout_is_refused(tmp_path):
    p, _ = guard(tmp_path, EVENT_NAME="pull_request_target")
    assert p.returncode == 2
    assert "can't tell which commit" in p.stdout


@pytest.mark.parametrize("sha", ["", "abc", "A" * 40])
def test_prt_without_a_valid_head_sha_is_refused(tmp_path, repo, sha):
    git(repo["dir"], "checkout", "-q", "--detach", repo["main"])
    p, _ = guard(tmp_path, cwd=repo["dir"], EVENT_NAME="pull_request_target", PR_HEAD_SHA=sha,
                 GITHUB_WORKSPACE=str(repo["dir"]))
    assert p.returncode == 2


def test_prt_refusal_comes_before_the_token_check(tmp_path, repo):
    p, _ = prt(tmp_path, repo, repo["head"], HAS_TOKEN="false", PR_HEAD_REPO=FORK)
    assert p.returncode == 2
    assert not (tmp_path / "out").exists() or "skip=true" not in (tmp_path / "out").read_text()


@pytest.mark.parametrize("value", ["", "yes", "True", "false "])
def test_comment_must_be_true_or_false(tmp_path, value):
    p, out = guard(tmp_path, COMMENT=value)
    assert p.returncode == 2
    assert "comment must be true or false" in p.stdout
    assert out == {}


def test_comment_false_still_scans(tmp_path):
    p, out = guard(tmp_path, COMMENT="false")
    assert p.returncode == 0 and out["skip"] == "false"
