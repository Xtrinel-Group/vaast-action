"""Static checks on action.yml and the workflows."""

import json
import re
from pathlib import Path

import pytest
import yaml
from conftest import ROOT

ACTION = yaml.safe_load((ROOT / "action.yml").read_text())
STEPS = ACTION["runs"]["steps"]
HOOK = "${{ github.repository == 'Xtrinel-Group/vaast-action' }}"
WORKFLOWS = sorted((ROOT / ".github" / "workflows").glob("*.yml"))


def all_steps():
    yield "action.yml", STEPS
    for wf in WORKFLOWS:
        for name, job in yaml.safe_load(wf.read_text())["jobs"].items():
            yield f"{wf.name}:{name}", job.get("steps", [])


def test_action_is_composite():
    assert ACTION["runs"]["using"] == "composite"


@pytest.mark.parametrize("where,steps", list(all_steps()))
def test_no_expressions_inside_run_scripts(where, steps):
    for step in steps:
        assert "${{" not in step.get("run", ""), f"{where}: {step.get('name')}"


def test_action_steps_only_run_scripts_from_the_action():
    for step in STEPS:
        if "run" in step:
            assert re.fullmatch(r'bash "\$GITHUB_ACTION_PATH/scripts/[a-z]+\.sh"', step["run"]), step["run"]


def test_test_hook_is_gated_on_the_repository_context_only():
    gated = [s for s in STEPS if "TEST_HOOK_ACTIVE" in s.get("env", {})]
    assert {s["id"] for s in gated} == {"guard", "install"}
    for s in gated:
        assert s["env"]["TEST_HOOK_ACTIVE"] == HOOK


def test_scripts_never_read_github_repository():
    for script in [*(ROOT / "scripts").glob("*.sh"), *(ROOT / "scripts").glob("*.py")]:
        assert "GITHUB_REPOSITORY" not in script.read_text(), script.name


def test_test_overrides_are_only_read_behind_the_hook():
    text = (ROOT / "scripts" / "install.sh").read_text()
    hook_block = text.split('if [ "${TEST_HOOK_ACTIVE:-}" = "true" ]; then', 1)[1].split("\nfi\n", 1)[0]
    for var in ("VAAST_ACTION_TEST_TRUST_DIR", "VAAST_ACTION_TEST_DOWNLOAD_BASE", "VAAST_ACTION_TEST_TLOG",
                "VAAST_ACTION_TEST_COSIGN_BASE", "VAAST_ACTION_TEST_COSIGN_MIRROR", "VAAST_ACTION_TEST_RETRY_DELAYS"):
        code = "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))
        assert code.count(var) == hook_block.count(var) >= 1, var
    assert "--insecure-ignore-tlog" not in text.replace(hook_block, "")


def test_no_input_can_turn_verification_off():
    # cosign-mirror only picks where cosign is downloaded from; the pin
    # still decides whether it runs.
    assert set(ACTION["inputs"]) == {"ci-token", "config", "profile", "fail-on", "version", "fork-behavior",
                                     "comment", "api-base", "cosign-mirror"}


def test_cosign_mirror_is_off_by_default():
    assert ACTION["inputs"]["cosign-mirror"]["default"] == "false"
    install = next(s for s in STEPS if s.get("id") == "install")
    assert install["env"]["VAAST_COSIGN_MIRROR"] == "${{ inputs.cosign-mirror }}"


def test_token_only_reaches_the_mask_and_scan_steps():
    holders = [s["name"] for s in STEPS if "inputs.ci-token }}" in str(s.get("env", {}))]
    assert holders == ["Mask secrets", "Scan"]
    guard = next(s for s in STEPS if s.get("id") == "guard")
    assert guard["env"]["HAS_TOKEN"] == "${{ inputs.ci-token != '' }}"


def test_every_input_reaches_scripts_through_env():
    used = set(re.findall(r"inputs\.([a-z-]+)", str([s.get("env", {}) for s in STEPS])))
    assert used == set(ACTION["inputs"])


def test_masking_runs_first():
    assert STEPS[0]["name"] == "Mask secrets"


def test_later_steps_skip_when_guard_says_so():
    for s in STEPS[2:-1]:
        assert s["if"] == "steps.guard.outputs.skip != 'true'", s["name"]


COMMENT_IF = ("${{ !cancelled() && steps.guard.outputs.skip == 'false' && inputs.comment == 'true' "
              "&& github.event_name == 'pull_request' }}")


def test_comment_step_is_last_and_only_runs_after_a_guard_pass():
    # !cancelled(): findings fail the scan step and still get a comment,
    # but a cancelled run never overwrites a newer run's comment.
    # skip == 'false', not != 'true': a guard that failed set no output.
    step = STEPS[-1]
    assert step["name"] == "Comment on the pull request"
    assert step["if"] == COMMENT_IF
    assert step["run"] == 'bash "$GITHUB_ACTION_PATH/scripts/comment.sh"'


def test_only_the_comment_step_gets_the_github_token():
    holders = [s["name"] for s in STEPS if "github.token" in str(s.get("env", {}))]
    assert holders == ["Comment on the pull request"]
    env = STEPS[-1]["env"]
    assert env["GITHUB_TOKEN"] == "${{ github.token }}"
    assert env["API_URL"] == "${{ github.api_url }}"
    assert env["REPORT_DIR"] == "${{ steps.scan.outputs.report-dir }}"


def test_comment_wrapper_runs_python_isolated():
    text = (ROOT / "scripts" / "comment.sh").read_text()
    assert 'exec python3 -I "$GITHUB_ACTION_PATH/scripts/comment.py"' in text


@pytest.mark.parametrize("where,steps", list(all_steps()))
def test_remote_actions_are_pinned_to_a_full_sha(where, steps):
    for step in steps:
        uses = step.get("uses")
        if uses and not uses.startswith("./"):
            assert re.fullmatch(r"[\w.-]+/[\w./-]+@[0-9a-f]{40}", uses), f"{where}: {uses}"


def test_cosign_is_pinned():
    # install.sh downloads cosign itself and checks it against this pin.
    # The workflows install the same version for the tests.
    pin = json.loads((ROOT / "versions" / "cosign.json").read_text())
    assert pin["version"] == "v2.6.6"
    assert set(pin["assets"]) == {"cosign-linux-amd64", "cosign-linux-arm64"}
    for sha in pin["assets"].values():
        assert re.fullmatch(r"[0-9a-f]{64}", sha)
    workflow = yaml.safe_load((ROOT / ".github" / "workflows" / "self-test.yml").read_text())
    assert workflow["env"]["COSIGN_VERSION"] == pin["version"]
    assert not any("cosign-installer" in str(s.get("uses", "")) for s in STEPS)


def test_install_runs_only_the_downloaded_cosign():
    install = (ROOT / "scripts" / "install.sh").read_text()
    code = [line.strip() for line in install.splitlines() if not line.lstrip().startswith("#")]
    assert [line for line in code if "verify-blob" in line] == [
        '"$cosign" verify-blob ${tlog_flags[@]+"${tlog_flags[@]}"} --key "$pub" '
        '--bundle "$dl/SHA256SUMS.cosign.bundle" "$dl/SHA256SUMS" >/dev/null ||']
    assert 'cosign="$work/cosign/cosign"' in install


def test_production_download_sources_and_retries():
    install = (ROOT / "scripts" / "install.sh").read_text()
    assert 'COSIGN_BASE="https://github.com/sigstore/cosign/releases/download"' in install
    assert 'COSIGN_MIRROR_BASE="https://r2.xtrinel.com/cosign"' in install
    assert "retry_delays=(5 10 15)" in install


def test_trusted_files_live_in_the_repo():
    install = (ROOT / "scripts" / "install.sh").read_text()
    assert 'pub="$trust_dir/keys/vaast-cli-release.pub"' in install
    assert 'pin_file="$trust_dir/versions/$version.json"' in install
    assert 'cosign_pin_file="$trust_dir/versions/cosign.json"' in install
    assert 'trust_dir="${GITHUB_ACTION_PATH:?}"' in install


def test_repo_has_no_payload_or_detection_content():
    # This repo is only a wrapper: no probe library, no detection rules.
    banned = re.compile(r'"probes"\s*:|"detection"\s*:|"categories"\s*:|payloads\.json')
    for path in ROOT.rglob("*"):
        if ".git" in path.parts or ".venv" in path.parts or not path.is_file() or path.suffix in {".pyc"}:
            continue
        if path == Path(__file__):
            continue
        assert not banned.search(path.read_text(errors="ignore")), path
