#!/usr/bin/env bash
# Download cosign and the vaast CLI, and check the CLI twice before
# anything is unpacked:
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
# The cosign that does the signature check is downloaded here too, and has
# to match the sha256 pinned in versions/cosign.json before it runs. It
# comes from GitHub. With VAAST_COSIGN_MIRROR=true (the cosign-mirror
# input) I fall back to a copy on r2.xtrinel.com, but only after every
# attempt at GitHub has failed. The mirror is checked against the same
# pin, so it can't change what runs. Without it, a GitHub failure fails
# the install.
#
# Every download is retried (4 attempts, 5/10/15s apart). Each attempt goes
# to a temporary file that only takes the real name once curl succeeds, so
# a cut-off transfer is never used. A hash or signature mismatch is never
# retried: that's a refusal, not a network problem.
#
# Env: VAAST_VERSION, VAAST_TARGET, VAAST_COSIGN_MIRROR, TEST_HOOK_ACTIVE, RUNNER_TEMP,
# GITHUB_ACTION_PATH, GITHUB_OUTPUT. When TEST_HOOK_ACTIVE is "true" (only
# in this action's own repo, see action.yml) the self-tests can point
# VAAST_ACTION_TEST_TRUST_DIR, VAAST_ACTION_TEST_DOWNLOAD_BASE,
# VAAST_ACTION_TEST_COSIGN_BASE, VAAST_ACTION_TEST_COSIGN_MIRROR,
# VAAST_ACTION_TEST_RETRY_DELAYS and VAAST_ACTION_TEST_TLOG at a throwaway
# release.
set -euo pipefail

DOWNLOAD_BASE="https://r2.xtrinel.com/vaast-cli"
# Both serve <base>/<cosign version>/cosign-linux-<arch>.
COSIGN_BASE="https://github.com/sigstore/cosign/releases/download"
# PLACEHOLDER: this mirror path is still to be confirmed and populated.
# It's only used when the cosign-mirror input is true.
COSIGN_MIRROR_BASE="https://r2.xtrinel.com/cosign"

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
case "${VAAST_COSIGN_MIRROR:-false}" in
  true | false) ;;
  *) fail "cosign-mirror must be true or false, not '${VAAST_COSIGN_MIRROR}'." ;;
esac
case "$target" in
  x86_64-*) cosign_asset="cosign-linux-amd64" ;;
  aarch64-*) cosign_asset="cosign-linux-arm64" ;;
esac

trust_dir="${GITHUB_ACTION_PATH:?}"
base="$DOWNLOAD_BASE"
cosign_base="$COSIGN_BASE"
cosign_mirror="$COSIGN_MIRROR_BASE"
curl_proto="=https"
# Seconds to wait before the 2nd, 3rd and 4th attempt at a download.
retry_delays=(5 10 15)
tlog_flags=()
if [ "${TEST_HOOK_ACTIVE:-}" = "true" ]; then
  trust_dir="${VAAST_ACTION_TEST_TRUST_DIR:-$trust_dir}"
  base="${VAAST_ACTION_TEST_DOWNLOAD_BASE:-$base}"
  cosign_base="${VAAST_ACTION_TEST_COSIGN_BASE:-$cosign_base}"
  cosign_mirror="${VAAST_ACTION_TEST_COSIGN_MIRROR:-$cosign_mirror}"
  if [ -n "${VAAST_ACTION_TEST_RETRY_DELAYS:-}" ]; then
    [[ "$VAAST_ACTION_TEST_RETRY_DELAYS" =~ ^[0-9]+( [0-9]+)*$ ]] || fail "bad VAAST_ACTION_TEST_RETRY_DELAYS."
    read -r -a retry_delays <<<"$VAAST_ACTION_TEST_RETRY_DELAYS"
  fi
  curl_proto="=https,http"
  if [ "${VAAST_ACTION_TEST_TLOG:-}" = "off" ]; then
    tlog_flags=(--insecure-ignore-tlog=true)
  fi
fi

pin_file="$trust_dir/versions/$version.json"
pub="$trust_dir/keys/vaast-cli-release.pub"
cosign_pin_file="$trust_dir/versions/cosign.json"
[ -f "$pin_file" ] || fail "This action has no pinned hash for vaast $version. Use a version listed in its versions/ directory, or a newer action release."
[ -f "$pub" ] || fail "This action has no release public key (keys/vaast-cli-release.pub)."
[ -f "$cosign_pin_file" ] || fail "This action has no pinned hash for cosign (versions/cosign.json)."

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

cosign_pin="$(python3 -I - "$cosign_pin_file" "$cosign_asset" <<'PY'
import json, re, sys
path, asset = sys.argv[1:]
with open(path, encoding="utf-8") as f:
    pin = json.load(f)
version = pin.get("version")
if not isinstance(version, str) or not re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+", version):
    sys.exit(f"{path} has no cosign version")
sha = pin.get("assets", {}).get(asset)
if not (isinstance(sha, str) and re.fullmatch(r"[0-9a-f]{64}", sha)):
    sys.exit(f"{path} has no sha256 for {asset}")
print(version, sha)
PY
)" || fail "Couldn't read the pinned hash for cosign ($cosign_asset)."
read -r cosign_version cosign_sha <<<"$cosign_pin"

file="vaast-$version-$target.tar.gz"
work="$(mktemp -d "${RUNNER_TEMP:?}/vaast.XXXXXXXX")"
dl="$work/download"
mkdir "$dl"

# download URL DEST: up to 1 + ${#retry_delays[@]} attempts. Each attempt
# starts from an empty DEST.part, and only a complete, error-free transfer
# is renamed to DEST. On failure nothing is left at either name.
download() {
  local url="$1" dest="$2" part="$2.part" attempt=0
  while :; do
    rm -f -- "$part"
    if curl --proto "$curl_proto" --tlsv1.2 -fsSL --connect-timeout 30 --max-filesize 209715200 \
      -o "$part" "$url"; then
      mv -f -- "$part" "$dest"
      return 0
    fi
    rm -f -- "$part"
    [ "$attempt" -lt "${#retry_delays[@]}" ] || return 1
    printf 'Download of %s failed (attempt %d of %d), retrying in %ss.\n' \
      "$url" "$((attempt + 1))" "$((${#retry_delays[@]} + 1))" "${retry_delays[$attempt]}"
    sleep "${retry_delays[$attempt]}"
    attempt=$((attempt + 1))
  done
}

fetch() {
  download "$base/$version/$1" "$dl/$1" || fail "Couldn't download $base/$version/$1"
}

# cosign: GitHub, then the mirror if it's turned on. Whichever one
# answers, the bytes have to match the pin; a mismatch fails here and
# never moves on to the other source.
cosign_sources=("$cosign_base")
if [ "${VAAST_COSIGN_MIRROR:-false}" = "true" ]; then
  cosign_sources+=("$cosign_mirror")
fi
cosign_from=""
for src in "${cosign_sources[@]}"; do
  if download "$src/$cosign_version/$cosign_asset" "$dl/$cosign_asset"; then
    cosign_from="$src"
    break
  fi
  printf '::warning title=VAAST::%s\n' "Couldn't download cosign from $src."
done
[ -n "$cosign_from" ] || fail "Couldn't download cosign $cosign_version from ${cosign_sources[*]}."
cosign_actual="$(sha256_of "$dl/$cosign_asset")"
if [ "$cosign_actual" != "$cosign_sha" ]; then
  fail "$cosign_asset from $cosign_from doesn't match the hash pinned in this action (expected $cosign_sha, got $cosign_actual). Not running it."
fi
mkdir "$work/cosign"
mv -- "$dl/$cosign_asset" "$work/cosign/cosign"
chmod 0755 "$work/cosign/cosign"
cosign="$work/cosign/cosign"

fetch "$file"
fetch SHA256SUMS
fetch SHA256SUMS.cosign.bundle

actual="$(sha256_of "$dl/$file")"
if [ "$actual" != "$expected" ]; then
  fail "$file doesn't match the hash pinned in this action (expected $expected, got $actual). Not running it."
fi

"$cosign" verify-blob ${tlog_flags[@]+"${tlog_flags[@]}"} --key "$pub" --bundle "$dl/SHA256SUMS.cosign.bundle" "$dl/SHA256SUMS" >/dev/null ||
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
