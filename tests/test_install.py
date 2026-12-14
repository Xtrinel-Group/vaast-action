"""install.sh: the byte pin and the signature, both before anything is unpacked."""

import json

import fake_release as fr
import pytest
from conftest import ROOT, outputs, run

TARGET = "x86_64-unknown-linux-musl"


def env_for(release, tmp_path, **extra):
    temp = tmp_path / "runner-temp"
    temp.mkdir(exist_ok=True)
    env = {
        "VAAST_VERSION": release["version"],
        "VAAST_TARGET": TARGET,
        "TEST_HOOK_ACTIVE": "true",
        "VAAST_ACTION_TEST_TRUST_DIR": str(release["trust"]),
        "VAAST_ACTION_TEST_DOWNLOAD_BASE": release["server"].url,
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
        f"/{release['version']}/{tarball_name(release)}",
        f"/{release['version']}/SHA256SUMS",
        f"/{release['version']}/SHA256SUMS.cosign.bundle",
    ]


def test_aarch64_uses_its_own_pin(release, tmp_path):
    p = run("install.sh", env_for(release, tmp_path, VAAST_TARGET="aarch64-unknown-linux-musl"))
    assert p.returncode == 0, p.stdout + p.stderr
    assert release["hashes"]["aarch64-unknown-linux-musl"] in p.stdout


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
