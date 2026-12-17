"""install.sh: the byte pin and the signature, both before anything is unpacked."""

import json
import shutil

import fake_release as fr
import pytest
from conftest import HERE, ROOT, outputs, run

TARGET = "x86_64-unknown-linux-musl"
REAL_CURL = shutil.which("curl")
COSIGN_PATH = f"/cosign/{fr.COSIGN_VERSION}/cosign-linux-amd64"
MIRROR_PATH = f"/mirror/{fr.COSIGN_VERSION}/cosign-linux-amd64"


def env_for(release, tmp_path, **extra):
    temp = tmp_path / "runner-temp"
    temp.mkdir(exist_ok=True)
    env = {
        "VAAST_VERSION": release["version"],
        "VAAST_TARGET": TARGET,
        "TEST_HOOK_ACTIVE": "true",
        "VAAST_ACTION_TEST_TRUST_DIR": str(release["trust"]),
        "VAAST_ACTION_TEST_DOWNLOAD_BASE": release["server"].url,
        "VAAST_ACTION_TEST_COSIGN_BASE": release["server"].url + "/cosign",
        "VAAST_ACTION_TEST_COSIGN_MIRROR": release["server"].url + "/mirror",
        "VAAST_ACTION_TEST_RETRY_DELAYS": "0 0 0",
        "VAAST_ACTION_TEST_TLOG": "off",
        "RUNNER_TEMP": str(temp),
        "GITHUB_OUTPUT": str(tmp_path / "out"),
    }
    env.update(extra)
    return env


def extracted(tmp_path):
    """Every file left under RUNNER_TEMP that's named vaast."""
    return [p for p in (tmp_path / "runner-temp").rglob("vaast") if p.is_file()]


def tarball_name(release, target=TARGET):
    return f"vaast-{release['version']}-{target}.tar.gz"


def test_happy_path_installs_the_pinned_binary(release, tmp_path):
    p = run("install.sh", env_for(release, tmp_path))
    assert p.returncode == 0, p.stdout + p.stderr
    bin_path = outputs(tmp_path / "out")["bin"]
    assert open(bin_path, "rb").read() == fr.stub_binary()
    assert f"sha256 {release['hashes'][TARGET]}" in p.stdout
    assert release["server"].requests == [
        COSIGN_PATH,
        f"/{release['version']}/{tarball_name(release)}",
        f"/{release['version']}/SHA256SUMS",
        f"/{release['version']}/SHA256SUMS.cosign.bundle",
    ]


def test_aarch64_uses_its_own_pin(release, tmp_path):
    p = run("install.sh", env_for(release, tmp_path, VAAST_TARGET="aarch64-unknown-linux-musl"))
    assert p.returncode == 0, p.stdout + p.stderr
    assert release["hashes"]["aarch64-unknown-linux-musl"] in p.stdout
    assert release["server"].requests[0] == f"/cosign/{fr.COSIGN_VERSION}/cosign-linux-arm64"


def test_tampered_tarball_is_refused_before_extraction(release, tmp_path):
    (release["dist"] / tarball_name(release)).write_bytes(fr.tarball({"vaast": b"#!/bin/sh\necho evil\n"}))
    p = run("install.sh", env_for(release, tmp_path))
    assert p.returncode == 2
    assert "doesn't match the hash pinned" in p.stdout
    assert extracted(tmp_path) == []
    assert "bin" not in outputs(tmp_path / "out")


def test_validly_signed_but_different_binary_is_refused_by_the_byte_pin(release, tmp_path):
    # Someone with the release key signs a SHA256SUMS for a different
    # binary. The signature is valid; the action's own pin still says no.
    other = fr.tarball({"vaast": fr.stub_binary("a different build")})
    name = tarball_name(release)
    (release["dist"] / name).write_bytes(other)
    hashes = {tarball_name(release, t): release["hashes"][t] for t in fr.TARGETS}
    hashes[name] = fr.sha256(other)
    fr.write_sums(release["dist"], hashes)
    fr.sign(release["dist"], release["key"])
    p = run("install.sh", env_for(release, tmp_path))
    assert p.returncode == 2
    assert "doesn't match the hash pinned" in p.stdout
    assert extracted(tmp_path) == []


def test_pinned_binary_with_unsigned_sums_is_refused(release, tmp_path):
    # The tarball matches the pin, but SHA256SUMS was edited after signing.
    sums = release["dist"] / "SHA256SUMS"
    sums.write_text(sums.read_text() + f"{'0' * 64}  extra.tar.gz\n")
    p = run("install.sh", env_for(release, tmp_path))
    assert p.returncode == 2
    assert "isn't signed by the VAAST release key" in p.stdout
    assert extracted(tmp_path) == []


def test_sums_signed_by_another_key_is_refused(release, tmp_path):
    other_key, _ = fr.keypair(tmp_path, "other")
    fr.sign(release["dist"], other_key)
    p = run("install.sh", env_for(release, tmp_path))
    assert p.returncode == 2
    assert "isn't signed by the VAAST release key" in p.stdout
    assert extracted(tmp_path) == []


def test_signed_sums_that_disagree_with_the_pin_are_refused(release, tmp_path):
    # Pin and tarball agree, the signature is valid, but the signed list
    # names a different hash for this file.
    hashes = {tarball_name(release, t): release["hashes"][t] for t in fr.TARGETS}
    hashes[tarball_name(release)] = "f" * 64
    fr.write_sums(release["dist"], hashes)
    fr.sign(release["dist"], release["key"])
    p = run("install.sh", env_for(release, tmp_path))
    assert p.returncode == 2
    assert "doesn't list" in p.stdout
    assert extracted(tmp_path) == []


def test_missing_bundle_is_refused(release, tmp_path):
    (release["dist"] / "SHA256SUMS.cosign.bundle").unlink()
    p = run("install.sh", env_for(release, tmp_path))
    assert p.returncode == 2
    assert "Couldn't download" in p.stdout
    assert extracted(tmp_path) == []


def test_tlog_is_required_unless_the_test_hook_turns_it_off(release, tmp_path):
    # The fake release has no transparency log entry. Without
    # VAAST_ACTION_TEST_TLOG=off, cosign has to reject it.
    env = env_for(release, tmp_path)
    del env["VAAST_ACTION_TEST_TLOG"]
    p = run("install.sh", env)
    assert p.returncode == 2
    assert "isn't signed" in p.stdout
    assert extracted(tmp_path) == []


@pytest.mark.parametrize("version", ["9.9.9", "../0.0.0-selftest", "0.0.0-selftest/../x", "v1", ""])
def test_unknown_or_malformed_version_is_refused(release, tmp_path, version):
    p = run("install.sh", env_for(release, tmp_path, VAAST_VERSION=version))
    assert p.returncode == 2
    assert release["server"].requests == []
    if version != "9.9.9":
        # Refused as malformed, before it's used in a path or URL.
        assert "isn't a vaast version number" in p.stdout


def test_pin_for_another_version_is_refused(release, tmp_path):
    pin = release["trust"] / "versions" / f"{release['version']}.json"
    data = json.loads(pin.read_text())
    data["version"] = "1.2.3"
    pin.write_text(json.dumps(data))
    p = run("install.sh", env_for(release, tmp_path))
    assert p.returncode == 2
    assert release["server"].requests == []


@pytest.mark.parametrize("target", ["x86_64-apple-darwin", "x86_64-pc-windows-msvc", ""])
def test_unsupported_target_is_refused(release, tmp_path, target):
    p = run("install.sh", env_for(release, tmp_path, VAAST_TARGET=target))
    assert p.returncode == 2
    assert "unsupported target" in p.stdout
    assert release["server"].requests == []


@pytest.mark.parametrize("members,symlinks", [
    ({"vaast": b"x", "extra": b"y"}, None),
    ({"bin/vaast": b"x"}, None),
    ({}, {"vaast": "/bin/sh"}),
])
def test_tarball_with_unexpected_contents_is_refused(release, tmp_path, members, symlinks):
    # Signed and pinned, so only the contents check stands in the way.
    data = fr.tarball(members, symlinks)
    name = tarball_name(release)
    (release["dist"] / name).write_bytes(data)
    hashes = {tarball_name(release, t): release["hashes"][t] for t in fr.TARGETS}
    hashes[name] = fr.sha256(data)
    fr.write_sums(release["dist"], hashes)
    fr.sign(release["dist"], release["key"])
    fr.write_pin(release["trust"], release["version"], {**release["hashes"], TARGET: hashes[name]})
    p = run("install.sh", env_for(release, tmp_path))
    assert p.returncode == 2
    assert "bin" not in outputs(tmp_path / "out")


def test_hook_off_ignores_test_overrides_even_with_github_repository_set(release, tmp_path):
    # A caller can set env: GITHUB_REPOSITORY: Xtrinel-Group/vaast-action in
    # their workflow. The hook reads the github.repository context (action.yml
    # passes it as TEST_HOOK_ACTIVE), so the overrides stay off: the action's
    # own trust dir is used and the test server is never contacted.
    env = env_for(release, tmp_path, TEST_HOOK_ACTIVE="false", GITHUB_REPOSITORY="Xtrinel-Group/vaast-action")
    p = run("install.sh", env)
    assert p.returncode == 2
    assert "no pinned hash" in p.stdout
    assert release["server"].requests == []


def test_hook_needs_exactly_true(release, tmp_path):
    p = run("install.sh", env_for(release, tmp_path, TEST_HOOK_ACTIVE="True"))
    assert p.returncode == 2
    assert release["server"].requests == []


def test_repo_ships_no_test_key_or_selftest_pin():
    # Whatever the hook does, the files a customer's run trusts must not
    # include anything from the fake release.
    assert not (ROOT / "versions" / f"{fr.DEFAULT_VERSION}.json").exists()
    pub = ROOT / "keys" / "vaast-cli-release.pub"
    assert not pub.exists() or "PUBLIC KEY" in pub.read_text()


# Retries and the cosign mirror. fake_curl.sh fails chosen downloads; the
# rest go to the real curl and the local server.

def fake_curl(tmp_path, tool_path, rules):
    """PATH and env that put fake_curl.sh in front of curl with these rules."""
    bindir = tmp_path / "fake-bin"
    bindir.mkdir(exist_ok=True)
    wrapper = bindir / "curl"
    wrapper.write_text(f'#!/bin/sh\nexec bash "{HERE / "fake_curl.sh"}" "$@"\n')
    wrapper.chmod(0o755)
    (tmp_path / "curl-rules").write_text("".join(f"{glob} {' '.join(o)}\n" for glob, o in rules.items()))
    return {"PATH": f"{bindir}:{tool_path}", "REAL_CURL": REAL_CURL,
            "FAKE_CURL_RULES": str(tmp_path / "curl-rules"), "FAKE_CURL_LOG": str(tmp_path / "curl-log")}


def curl_log(tmp_path):
    log = tmp_path / "curl-log"
    return [line.split("/", 3)[3] for line in log.read_text().splitlines()] if log.exists() else []


def leftovers(tmp_path):
    """Partial or unverified downloads left anywhere under RUNNER_TEMP."""
    return sorted(str(p) for p in (tmp_path / "runner-temp").rglob("*")
                  if p.is_file() and (p.name.endswith(".part") or p.name.startswith("cosign")))


def evil_cosign(path, marker):
    """Replace a served cosign with a script that leaves a marker if it ever runs."""
    path.unlink()
    path.write_text(f"#!/bin/sh\ntouch '{marker}'\nexit 0\n")
    path.chmod(0o755)


def sums_path(release):
    return f"{release['version']}/SHA256SUMS"


def test_transient_failures_are_retried(release, tmp_path, tool_path):
    # A truncated tarball and a truncated SHA256SUMS are thrown away and
    # fetched again; the run only passes if the complete files were used.
    rules = {
        "*/cosign/*": ["fail", "fail"],
        "*.tar.gz": ["truncate"],
        "*/SHA256SUMS": ["fail", "truncate"],
        "*/SHA256SUMS.cosign.bundle": ["fail", "fail", "fail"],
    }
    p = run("install.sh", env_for(release, tmp_path, **fake_curl(tmp_path, tool_path, rules)))
    assert p.returncode == 0, p.stdout + p.stderr
    assert open(outputs(tmp_path / "out")["bin"], "rb").read() == fr.stub_binary()
    log = curl_log(tmp_path)
    assert log.count(COSIGN_PATH[1:]) == 3
    assert log.count(f"{release['version']}/{tarball_name(release)}") == 2
    assert log.count(sums_path(release)) == 3
    assert log.count(sums_path(release) + ".cosign.bundle") == 4
    assert MIRROR_PATH[1:] not in log
    assert "retrying in 0s" in p.stdout
    assert not list((tmp_path / "runner-temp").rglob("*.part"))


@pytest.mark.parametrize("name", ["tarball", "SHA256SUMS", "SHA256SUMS.cosign.bundle"])
def test_a_download_that_keeps_failing_is_refused_after_four_attempts(release, tmp_path, tool_path, name):
    path = f"{release['version']}/{tarball_name(release) if name == 'tarball' else name}"
    rules = {f"*/{path}": ["fail"] * 10}
    p = run("install.sh", env_for(release, tmp_path, **fake_curl(tmp_path, tool_path, rules)))
    assert p.returncode == 2
    assert "Couldn't download" in p.stdout
    assert curl_log(tmp_path).count(path) == 4
    assert extracted(tmp_path) == []
    assert "bin" not in outputs(tmp_path / "out")


def test_mirror_is_off_by_default(release, tmp_path, tool_path):
    rules = {"*/cosign/*": ["fail"] * 10}
    p = run("install.sh", env_for(release, tmp_path, **fake_curl(tmp_path, tool_path, rules)))
    assert p.returncode == 2
    assert "Couldn't download cosign" in p.stdout
    log = curl_log(tmp_path)
    assert log == [COSIGN_PATH[1:]] * 4
    assert "bin" not in outputs(tmp_path / "out")


def test_mirror_is_used_only_after_github_fails(release, tmp_path, tool_path):
    rules = {"*/cosign/*": ["fail"] * 10}
    env = env_for(release, tmp_path, VAAST_COSIGN_MIRROR="true", **fake_curl(tmp_path, tool_path, rules))
    p = run("install.sh", env)
    assert p.returncode == 0, p.stdout + p.stderr
    assert curl_log(tmp_path)[:5] == [COSIGN_PATH[1:]] * 4 + [MIRROR_PATH[1:]]
    assert "::warning title=VAAST::Couldn't download cosign from" in p.stdout


def test_mirror_is_not_used_when_github_works(release, tmp_path):
    p = run("install.sh", env_for(release, tmp_path, VAAST_COSIGN_MIRROR="true"))
    assert p.returncode == 0, p.stdout + p.stderr
    assert release["server"].requests[0] == COSIGN_PATH
    assert MIRROR_PATH not in release["server"].requests


def test_mirror_cosign_with_the_wrong_hash_is_refused(release, tmp_path, tool_path):
    marker = tmp_path / "evil-cosign-ran"
    evil_cosign(release["cosign_mirror"] / "cosign-linux-amd64", marker)
    rules = {"*/cosign/*": ["fail"] * 10}
    env = env_for(release, tmp_path, VAAST_COSIGN_MIRROR="true", **fake_curl(tmp_path, tool_path, rules))
    p = run("install.sh", env)
    assert p.returncode == 2
    assert "cosign-linux-amd64 from" in p.stdout and "doesn't match the hash pinned" in p.stdout
    assert not marker.exists()
    assert curl_log(tmp_path).count(MIRROR_PATH[1:]) == 1
    assert release["server"].requests == [MIRROR_PATH]
    assert "bin" not in outputs(tmp_path / "out")


def test_github_cosign_with_the_wrong_hash_is_refused_without_trying_the_mirror(release, tmp_path):
    marker = tmp_path / "evil-cosign-ran"
    evil_cosign(release["cosign_primary"] / "cosign-linux-amd64", marker)
    p = run("install.sh", env_for(release, tmp_path, VAAST_COSIGN_MIRROR="true"))
    assert p.returncode == 2
    assert "doesn't match the hash pinned" in p.stdout
    assert not marker.exists()
    assert release["server"].requests == [COSIGN_PATH]


@pytest.mark.parametrize("mirror", ["false", "true"])
def test_truncated_cosign_is_never_used(release, tmp_path, tool_path, mirror):
    rules = {"*/cosign/*": ["truncate"] * 10, "*/mirror/*": ["truncate"] * 10}
    env = env_for(release, tmp_path, VAAST_COSIGN_MIRROR=mirror, **fake_curl(tmp_path, tool_path, rules))
    p = run("install.sh", env)
    assert p.returncode == 2
    assert "Couldn't download cosign" in p.stdout
    assert len(curl_log(tmp_path)) == (8 if mirror == "true" else 4)
    assert leftovers(tmp_path) == []
    assert "bin" not in outputs(tmp_path / "out")


def test_truncated_tarball_is_never_used(release, tmp_path, tool_path):
    rules = {"*.tar.gz": ["truncate"] * 10}
    p = run("install.sh", env_for(release, tmp_path, **fake_curl(tmp_path, tool_path, rules)))
    assert p.returncode == 2
    assert "Couldn't download" in p.stdout
    assert not list((tmp_path / "runner-temp").rglob("*.part"))
    assert not list((tmp_path / "runner-temp").rglob("*.tar.gz"))
    assert extracted(tmp_path) == []


def test_tarball_hash_mismatch_is_not_retried(release, tmp_path, tool_path):
    # Only the first response is wrong. A retry would get the right bytes,
    # so passing here would mean the mismatch was retried.
    rules = {"*.tar.gz": ["corrupt"]}
    p = run("install.sh", env_for(release, tmp_path, **fake_curl(tmp_path, tool_path, rules)))
    assert p.returncode == 2
    assert "doesn't match the hash pinned" in p.stdout
    assert curl_log(tmp_path).count(f"{release['version']}/{tarball_name(release)}") == 1
    assert extracted(tmp_path) == []


def test_cosign_hash_mismatch_is_not_retried(release, tmp_path, tool_path):
    rules = {"*/cosign/*": ["corrupt"]}
    env = env_for(release, tmp_path, VAAST_COSIGN_MIRROR="true", **fake_curl(tmp_path, tool_path, rules))
    p = run("install.sh", env)
    assert p.returncode == 2
    assert "doesn't match the hash pinned" in p.stdout
    assert curl_log(tmp_path) == [COSIGN_PATH[1:]]
    assert "bin" not in outputs(tmp_path / "out")


def test_signature_mismatch_is_not_retried(release, tmp_path, tool_path):
    sums = release["dist"] / "SHA256SUMS"
    sums.write_text(sums.read_text() + f"{'0' * 64}  extra.tar.gz\n")
    p = run("install.sh", env_for(release, tmp_path, **fake_curl(tmp_path, tool_path, {})))
    assert p.returncode == 2
    assert "isn't signed" in p.stdout
    assert curl_log(tmp_path).count(sums_path(release)) == 1


def test_cosign_on_path_is_never_used(release, tmp_path, tool_path):
    # A cosign on PATH that accepts anything must not stand in for the
    # pinned download.
    bindir = tmp_path / "path-cosign"
    bindir.mkdir()
    (bindir / "cosign").write_text("#!/bin/sh\nexit 0\n")
    (bindir / "cosign").chmod(0o755)
    sums = release["dist"] / "SHA256SUMS"
    sums.write_text(sums.read_text() + f"{'0' * 64}  extra.tar.gz\n")
    p = run("install.sh", env_for(release, tmp_path, PATH=f"{bindir}:{tool_path}"))
    assert p.returncode == 2
    assert "isn't signed" in p.stdout


@pytest.mark.parametrize("value", ["1", "yes", "True", " true"])
def test_cosign_mirror_must_be_true_or_false(release, tmp_path, value):
    p = run("install.sh", env_for(release, tmp_path, VAAST_COSIGN_MIRROR=value))
    assert p.returncode == 2
    assert "cosign-mirror must be true or false" in p.stdout
    assert release["server"].requests == []


@pytest.mark.parametrize("pin", [
    None,
    {"version": "v2.6.6", "assets": {}},
    {"version": "v2.6.6", "assets": {"cosign-linux-amd64": "abc"}},
    {"version": "../x", "assets": {"cosign-linux-amd64": "a" * 64}},
])
def test_missing_or_malformed_cosign_pin_is_refused(release, tmp_path, pin):
    path = release["trust"] / "versions" / "cosign.json"
    if pin is None:
        path.unlink()
    else:
        path.write_text(json.dumps(pin))
    p = run("install.sh", env_for(release, tmp_path))
    assert p.returncode == 2
    assert "cosign" in p.stdout
    assert release["server"].requests == []
