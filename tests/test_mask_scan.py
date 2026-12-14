"""mask.sh and scan.sh."""

import re
import shutil

import fake_release as fr
import pytest
from conftest import outputs, run

TOKEN = "vaast_ci_tok_0123456789abcdef"


def masks(stdout):
    return re.findall(r"^::add-mask::(.*)$", stdout, re.M)


def test_token_is_masked(tmp_path):
    p = run("mask.sh", {"VAAST_CI_TOKEN": TOKEN, "VAAST_CONFIG": str(tmp_path / "none.yml")})
    assert p.returncode == 0
    assert masks(p.stdout) == [TOKEN]


def test_multiline_token_is_masked_line_by_line(tmp_path):
    # Raw bytes: text mode would turn a stray \r into a newline and hide it.
    p = run("mask.sh", {"VAAST_CI_TOKEN": "first-line-1234\r\nsecond-line-5678\n", "VAAST_CONFIG": "none"},
            text=False)
    assert p.stdout == b"::add-mask::first-line-1234\n::add-mask::second-line-5678\n"


def test_every_variable_vaast_yml_references_is_masked(tmp_path):
    cfg = tmp_path / "vaast.yml"
    cfg.write_text("version: 1\ntargets:\n  - name: a\n    url: ${PREVIEW_URL}/chat?key=${API_KEY}\n"
                   "    auth:\n      header: Authorization\n      value: Bearer ${BEARER_TOKEN}\n"
                   "  # ${NOT_SET} and $PLAIN and ${bad-name}\n")
    env = {"VAAST_CONFIG": str(cfg), "PREVIEW_URL": "http://localhost:8080", "API_KEY": "k-12345678",
           "BEARER_TOKEN": "line-one-secret\nline-two-secret", "PLAIN": "should-not-mask",
           "UNREFERENCED": "should-not-mask-either"}
    p = run("mask.sh", env)
    assert p.returncode == 0
    assert sorted(masks(p.stdout)) == sorted(["http://localhost:8080", "k-12345678", "line-one-secret",
                                              "line-two-secret"])


def test_very_short_values_are_not_masked(tmp_path):
    cfg = tmp_path / "vaast.yml"
    cfg.write_text("url: http://h:${PORT}/${PATH_PART}\n")
    p = run("mask.sh", {"VAAST_CONFIG": str(cfg), "PORT": "80", "PATH_PART": "chat"})
    assert masks(p.stdout) == ["chat"]


def test_mask_never_prints_values_outside_mask_commands(tmp_path):
    cfg = tmp_path / "vaast.yml"
    cfg.write_text("url: ${SECRET_URL}\n")
    p = run("mask.sh", {"VAAST_CI_TOKEN": TOKEN, "VAAST_CONFIG": str(cfg), "SECRET_URL": "https://s3cret.example"})
    other = [line for line in p.stdout.splitlines() if not line.startswith("::add-mask::")]
    assert TOKEN not in "\n".join(other) + p.stderr
    assert "s3cret" not in "\n".join(other) + p.stderr


# scan.sh -------------------------------------------------------------------

@pytest.fixture()
def stub(tmp_path):
    b = tmp_path / "bin" / "vaast"
    b.parent.mkdir()
    b.write_bytes(fr.stub_binary())
    b.chmod(0o755)
    return b


def scan(tmp_path, stub, **extra):
    env = {"VAAST_BIN": str(stub), "VAAST_CI_TOKEN": TOKEN, "VAAST_API_BASE": "https://api.xtrinel.com",
           "VAAST_CONFIG": "ci/vaast.yml", "VAAST_PROFILE": "nightly", "VAAST_FAIL_ON": "",
           "VAAST_STUB_LOG": str(tmp_path / "log"), "VAAST_STUB_EXIT": "0",
           "GITHUB_OUTPUT": str(tmp_path / "out")}
    env.update(extra)
    return run("scan.sh", env)


def test_scan_passes_inputs_as_args_and_token_via_env(tmp_path, stub):
    p = scan(tmp_path, stub)
    assert p.returncode == 0, p.stdout + p.stderr
    log = (tmp_path / "log").read_text()
    assert "argv: [scan] [--config] [ci/vaast.yml] [--profile] [nightly]\n" in log
    assert f"token={TOKEN}" in log and "api_base=https://api.xtrinel.com" in log
    assert TOKEN not in log.split("\n")[0]


def test_fail_on_is_passed_when_set(tmp_path, stub):
    scan(tmp_path, stub, VAAST_FAIL_ON="high")
    assert "[--fail-on] [high]" in (tmp_path / "log").read_text()


def test_input_with_spaces_and_dashes_stays_one_argument(tmp_path, stub):
    scan(tmp_path, stub, VAAST_CONFIG="my dir/--help.yml", VAAST_PROFILE="$(id)")
    assert "[--config] [my dir/--help.yml] [--profile] [$(id)]" in (tmp_path / "log").read_text()


@pytest.mark.parametrize("code", [0, 1, 2, 3, 4])
def test_exit_code_is_passed_through_and_set_as_output(tmp_path, stub, code):
    p = scan(tmp_path, stub, VAAST_STUB_EXIT=str(code))
    assert p.returncode == code
    assert outputs(tmp_path / "out") == {"exit-code": str(code)}


def test_vaast_output_cant_issue_workflow_commands(tmp_path, stub):
    p = scan(tmp_path, stub)
    lines = p.stdout.splitlines()
    m = re.fullmatch(r"::stop-commands::(vaast-[0-9a-f]{32})", lines[0])
    assert m, lines
    assert lines[-1] == f"::{m.group(1)}::"


def test_stop_token_is_random(tmp_path, stub):
    a = scan(tmp_path, stub).stdout.splitlines()[0]
    b = scan(tmp_path, stub).stdout.splitlines()[0]
    assert a != b


def test_missing_binary_fails(tmp_path):
    p = run("scan.sh", {"VAAST_BIN": str(tmp_path / "nope"), "GITHUB_OUTPUT": str(tmp_path / "out")})
    assert p.returncode == 2


@pytest.mark.skipif(not shutil.which("curl"), reason="needs curl")
@pytest.mark.parametrize("mode,code", [("clean", 0), ("vulnerable", 1)])
def test_stub_scan_against_the_mock_target(tmp_path, stub, mode, code):
    import threading
    from http.server import ThreadingHTTPServer

    import mock_target

    srv = ThreadingHTTPServer(("127.0.0.1", 0), mock_target.handler(mode))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        cfg = tmp_path / "vaast.yml"
        cfg.write_text("version: 1\ntargets:\n  - name: a\n    url: ${PREVIEW_URL}/chat\n")
        p = scan(tmp_path, stub, VAAST_STUB_EXIT="", VAAST_CONFIG=str(cfg),
                 PREVIEW_URL=f"http://127.0.0.1:{srv.server_address[1]}")
        assert p.returncode == code, p.stdout + p.stderr
    finally:
        srv.shutdown()
