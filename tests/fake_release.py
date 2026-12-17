#!/usr/bin/env python3
"""Build a throwaway vaast release for this action's tests.

    python3 -I tests/fake_release.py OUT_DIR [--version V]

OUT_DIR gets:
    release/<version>/   what the download server would serve: the two
                         tarballs, SHA256SUMS and SHA256SUMS.cosign.bundle
    release/cosign/<cosign version>/, release/mirror/<cosign version>/
                         cosign-linux-amd64 and cosign-linux-arm64, both
                         links to the cosign on PATH, as GitHub and the
                         mirror would serve them
    trust/               what the action's own repo carries: keys/,
                         versions/<version>.json and versions/cosign.json
                         (pinned to the local cosign's hash)
    cosign.key/.pub      the throwaway signing key (empty password)

The "binary" is tests/stub_vaast.sh. It's signed with a fresh cosign key
and no transparency log entry, so the action only accepts it with the test
hook on and VAAST_ACTION_TEST_TLOG=off. Needs cosign on PATH.
"""

import argparse
import functools
import hashlib
import io
import json
import os
import shutil
import subprocess
import tarfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
STUB = HERE / "stub_vaast.sh"
TARGETS = ("x86_64-unknown-linux-musl", "aarch64-unknown-linux-musl")
DEFAULT_VERSION = "0.0.0-selftest"
COSIGN_VERSION = "v2.6.6"
COSIGN_ASSETS = ("cosign-linux-amd64", "cosign-linux-arm64")


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def tarball(members: dict[str, bytes], symlinks: dict[str, str] | None = None) -> bytes:
    """A .tar.gz shaped like the real release: members at the root, mode 0755."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for name, data in members.items():
            info = tarfile.TarInfo(name)
            info.size, info.mode = len(data), 0o755
            tar.addfile(info, io.BytesIO(data))
        for name, dest in (symlinks or {}).items():
            info = tarfile.TarInfo(name)
            info.type, info.linkname = tarfile.SYMTYPE, dest
            tar.addfile(info)
    return buf.getvalue()


def stub_binary(marker: str = "") -> bytes:
    data = STUB.read_bytes()
    return data + (f"# {marker}\n".encode() if marker else b"")


def keypair(out: Path, prefix: str = "cosign") -> tuple[Path, Path]:
    env = {**os.environ, "COSIGN_PASSWORD": ""}
    subprocess.run(["cosign", "generate-key-pair", "--output-key-prefix", str(out / prefix)],
                   check=True, cwd=out, env=env, capture_output=True)
    return out / f"{prefix}.key", out / f"{prefix}.pub"


def write_sums(dist: Path, files: dict[str, str]) -> None:
    (dist / "SHA256SUMS").write_text("".join(f"{h}  {n}\n" for n, h in sorted(files.items())))


def sign(dist: Path, key: Path) -> None:
    env = {**os.environ, "COSIGN_PASSWORD": ""}
    subprocess.run(["cosign", "sign-blob", "--yes", "--tlog-upload=false", "--key", str(key),
                    "--bundle", str(dist / "SHA256SUMS.cosign.bundle"), str(dist / "SHA256SUMS")],
                   check=True, env=env, capture_output=True)


@functools.lru_cache(maxsize=None)
def file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def local_cosign() -> Path:
    found = shutil.which("cosign")
    if not found:
        raise SystemExit("cosign isn't on PATH")
    return Path(found).resolve()


def serve_cosign(base: Path, source: str, cosign: Path) -> Path:
    """Put cosign where install.sh looks for it on GitHub or the mirror."""
    d = base / source / COSIGN_VERSION
    d.mkdir(parents=True, exist_ok=True)
    for asset in COSIGN_ASSETS:
        (d / asset).unlink(missing_ok=True)
        (d / asset).symlink_to(cosign)
    return d


def write_cosign_pin(trust: Path, hashes: dict[str, str]) -> None:
    (trust / "versions").mkdir(parents=True, exist_ok=True)
    (trust / "versions" / "cosign.json").write_text(
        json.dumps({"version": COSIGN_VERSION, "assets": hashes}, indent=2) + "\n")


def write_pin(trust: Path, version: str, hashes: dict[str, str]) -> None:
    (trust / "versions").mkdir(parents=True, exist_ok=True)
    (trust / "versions" / f"{version}.json").write_text(
        json.dumps({"version": version, "targets": hashes}, indent=2) + "\n")


def build(out: Path, version: str = DEFAULT_VERSION) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    key, pub = keypair(out)
    dist = out / "release" / version
    dist.mkdir(parents=True, exist_ok=True)
    hashes = {}
    for target in TARGETS:
        data = tarball({"vaast": stub_binary()})
        name = f"vaast-{version}-{target}.tar.gz"
        (dist / name).write_bytes(data)
        hashes[target] = sha256(data)
    write_sums(dist, {f"vaast-{version}-{t}.tar.gz": h for t, h in hashes.items()})
    sign(dist, key)
    trust = out / "trust"
    (trust / "keys").mkdir(parents=True, exist_ok=True)
    (trust / "keys" / "vaast-cli-release.pub").write_bytes(pub.read_bytes())
    write_pin(trust, version, hashes)
    cosign = local_cosign()
    for source in ("cosign", "mirror"):
        serve_cosign(out / "release", source, cosign)
    write_cosign_pin(trust, {asset: file_sha256(cosign) for asset in COSIGN_ASSETS})
    return {"version": version, "key": key, "pub": pub, "dist": dist, "trust": trust,
            "base": out / "release", "hashes": hashes,
            "cosign_primary": out / "release" / "cosign" / COSIGN_VERSION,
            "cosign_mirror": out / "release" / "mirror" / COSIGN_VERSION}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("out", type=Path)
    ap.add_argument("--version", default=DEFAULT_VERSION)
    a = ap.parse_args()
    r = build(a.out, a.version)
    print(json.dumps({k: str(v) for k, v in r.items() if k != "hashes"}))


if __name__ == "__main__":
    main()
