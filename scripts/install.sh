#!/usr/bin/env bash
# Download the vaast CLI and check it twice before anything is unpacked:
#
#   1. The tarball's sha256 must equal the hash pinned in this action's
#      versions/<version>.json. That pin is part of the action ref you use,
#      so a change on the download server can't change what runs.
#   2. SHA256SUMS must carry a valid cosign signature from the release key
#      in keys/vaast-cli-release.pub (also part of this repo, never fetched),
#      and its line for the tarball must match the same hash.
#
# Both are required; there's no input to turn either off. The binary is
# only extracted after both pass.
#
# Env: VAAST_VERSION, VAAST_TARGET, TEST_HOOK_ACTIVE, RUNNER_TEMP,
# GITHUB_ACTION_PATH, GITHUB_OUTPUT. When TEST_HOOK_ACTIVE is "true" (only
# in this action's own repo, see action.yml) the self-tests can point
# VAAST_ACTION_TEST_TRUST_DIR, VAAST_ACTION_TEST_DOWNLOAD_BASE and
# VAAST_ACTION_TEST_TLOG at a throwaway release.
set -euo pipefail

DOWNLOAD_BASE="https://r2.xtrinel.com/vaast-cli"

fail() {
  printf '::error title=VAAST::%s\n' "$1"
  exit 2
}

sha256_of() {
  if command -v sha256sum >/dev/null 2>&1; then
    sha256sum -- "$1" | cut -d' ' -f1
  else
    shasum -a 256 -- "$1" | cut -d' ' -f1
  fi
}

version="${VAAST_VERSION:-}"
target="${VAAST_TARGET:-}"
# The version becomes part of a path and a URL, so it has to look like one.
[[ "$version" =~ ^[0-9]+\.[0-9]+\.[0-9]+(-[0-9A-Za-z]+(\.[0-9A-Za-z]+)*)?$ ]] ||
  fail "version '$version' isn't a vaast version number."
case "$target" in
  x86_64-unknown-linux-musl | aarch64-unknown-linux-musl) ;;
  *) fail "unsupported target '$target'." ;;
esac

trust_dir="${GITHUB_ACTION_PATH:?}"
base="$DOWNLOAD_BASE"
curl_proto="=https"
tlog_flags=()
if [ "${TEST_HOOK_ACTIVE:-}" = "true" ]; then
  trust_dir="${VAAST_ACTION_TEST_TRUST_DIR:-$trust_dir}"
  base="${VAAST_ACTION_TEST_DOWNLOAD_BASE:-$base}"
  curl_proto="=https,http"
  if [ "${VAAST_ACTION_TEST_TLOG:-}" = "off" ]; then
    tlog_flags=(--insecure-ignore-tlog=true)
  fi
fi

pin_file="$trust_dir/versions/$version.json"
pub="$trust_dir/keys/vaast-cli-release.pub"
[ -f "$pin_file" ] || fail "This action has no pinned hash for vaast $version. Use a version listed in its versions/ directory, or a newer action release."
[ -f "$pub" ] || fail "This action has no release public key (keys/vaast-cli-release.pub)."

expected="$(python3 -I - "$pin_file" "$version" "$target" <<'PY'
import json, re, sys
path, version, target = sys.argv[1:]
with open(path, encoding="utf-8") as f:
    pin = json.load(f)
if pin.get("version") != version:
    sys.exit(f"{path} is for version {pin.get('version')!r}, not {version!r}")
sha = pin.get("targets", {}).get(target)
if not isinstance(sha, str) or not re.fullmatch(r"[0-9a-f]{64}", sha):
    sys.exit(f"{path} has no sha256 for {target}")
print(sha)
PY
)" || fail "Couldn't read the pinned hash for vaast $version ($target)."

file="vaast-$version-$target.tar.gz"
work="$(mktemp -d "${RUNNER_TEMP:?}/vaast.XXXXXXXX")"
dl="$work/download"
mkdir "$dl"

fetch() {
  curl --proto "$curl_proto" --tlsv1.2 -fsSL --retry 3 --max-filesize 209715200 \
    -o "$dl/$1" "$base/$version/$1" || fail "Couldn't download $base/$version/$1"
}
fetch "$file"
fetch SHA256SUMS
fetch SHA256SUMS.cosign.bundle

actual="$(sha256_of "$dl/$file")"
if [ "$actual" != "$expected" ]; then
  fail "$file doesn't match the hash pinned in this action (expected $expected, got $actual). Not running it."
fi

cosign verify-blob ${tlog_flags[@]+"${tlog_flags[@]}"} --key "$pub" --bundle "$dl/SHA256SUMS.cosign.bundle" "$dl/SHA256SUMS" >/dev/null ||
  fail "SHA256SUMS for vaast $version isn't signed by the VAAST release key. Not running it."

listed="$(awk -v f="$file" '$2 == f || $2 == "*" f { print $1 }' "$dl/SHA256SUMS")"
if [ "$listed" != "$expected" ]; then
  fail "The signed SHA256SUMS doesn't list $file with the pinned hash. Not running it."
fi

# The release tarball holds exactly one file, vaast. Anything else is
# refused rather than unpacked.
members="$(tar -tzf "$dl/$file")" || fail "$file isn't a readable tarball."
[ "$members" = "vaast" ] || fail "$file doesn't contain just the vaast binary."
mkdir "$work/bin"
tar -xzf "$dl/$file" -C "$work/bin" --no-same-owner --no-same-permissions vaast
bin="$work/bin/vaast"
if [ -L "$bin" ] || [ ! -f "$bin" ]; then
  fail "vaast in $file isn't a regular file."
fi
chmod 0755 "$bin"
rm -rf "$dl"

printf 'Verified vaast %s (%s), sha256 %s\n' "$version" "$target" "$expected"
printf 'bin=%s\n' "$bin" >>"$GITHUB_OUTPUT"
