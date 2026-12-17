#!/usr/bin/env bash
# Opens an issue when versions/cosign.json falls behind cosign's latest
# release.
#
# The action downloads cosign itself and pins it by sha256, so Dependabot
# can't see it. This runs on a schedule and asks a human to move the pin;
# it never changes the pin itself, because the new hashes have to come from
# a signature-checked cosign_checksums.txt.
#
# A release has to be COOLDOWN_DAYS old (7, the same as Dependabot's
# cooldown) before it counts. There's at most one open issue per cosign
# version: if one with the same title is already open, this does nothing.
#
# Env: REPO (owner/name), GH_TOKEN. Optional: COOLDOWN_DAYS, NOW (epoch
# seconds, for tests). Run from the repo root.
set -euo pipefail

COSIGN_REPO=sigstore/cosign
cooldown_days="${COOLDOWN_DAYS:-7}"
now="${NOW:-$(date -u +%s)}"
semver='^v(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$'

fail() {
  printf '::error title=cosign pin::%s\n' "$1"
  exit 1
}

[ -n "${REPO:-}" ] || fail "REPO isn't set."
[[ "$cooldown_days" =~ ^[0-9]+$ ]] || fail "COOLDOWN_DAYS must be a whole number of days."

pinned="$(python3 -I -c 'import json; print(json.load(open("versions/cosign.json"))["version"])')" ||
  fail "Couldn't read the version from versions/cosign.json."
[[ "$pinned" =~ $semver ]] || fail "versions/cosign.json has version '$pinned', which isn't vX.Y.Z."

# /releases/latest already skips drafts and pre-releases.
latest_info="$(gh api "repos/$COSIGN_REPO/releases/latest" --jq '.tag_name + " " + .published_at')" ||
  fail "Couldn't read the latest $COSIGN_REPO release."
read -r latest published <<<"$latest_info"
# The tag ends up in an issue title, so anything odd stops here.
[[ "${latest:-}" =~ $semver ]] || fail "The latest $COSIGN_REPO release has tag '${latest:-}', which isn't vX.Y.Z."
published_epoch="$(python3 -I -c '
import datetime, sys
t = datetime.datetime.strptime(sys.argv[1], "%Y-%m-%dT%H:%M:%SZ")
print(int(t.replace(tzinfo=datetime.timezone.utc).timestamp()))' "${published:-}" 2>/dev/null)" ||
  fail "The latest $COSIGN_REPO release has an unreadable publish date '${published:-}'."

# Newer means strictly higher by version, not just different, so a pin
# that's ahead of /latest (say, while a release is being rolled back) is left
# alone.
if ! python3 -I -c '
import sys
v = lambda s: tuple(int(x) for x in s[1:].split("."))
sys.exit(0 if v(sys.argv[2]) > v(sys.argv[1]) else 1)' "$pinned" "$latest"; then
  echo "cosign pin $pinned is current (latest release is $latest)."
  exit 0
fi

age_days=$(((now - published_epoch) / 86400))
if [ "$age_days" -lt "$cooldown_days" ]; then
  echo "cosign $latest is out but only $age_days day(s) old; waiting until it's $cooldown_days days old."
  exit 0
fi

title="cosign pin is behind: $pinned -> $latest"
open_titles="$(gh api "repos/$REPO/issues?state=open&per_page=100" --paginate \
  --jq '.[] | select(.pull_request == null) | .title')" ||
  fail "Couldn't list this repo's open issues."
if grep -Fxq -- "$title" <<<"$open_titles"; then
  echo "An issue for $latest is already open."
  exit 0
fi

body="cosign $latest was released $age_days days ago; this action still pins $pinned in \`versions/cosign.json\`.

To move the pin:
1. Download \`cosign_checksums.txt\` for $latest and check its signature.
2. Put the sha256 of \`cosign-linux-amd64\` and \`cosign-linux-arm64\` from it into \`versions/cosign.json\`, with \`\"version\": \"$latest\"\`.
3. Set \`COSIGN_VERSION\` in \`.github/workflows/self-test.yml\` and in \`tests/fake_release.py\` to $latest. The unit job checks that the pin matches the binary cosign-installer verifies.
4. Upload the same two binaries to the mirror under \`cosign/$latest/\`.

Release notes: https://github.com/$COSIGN_REPO/releases/tag/$latest

This issue was opened by the cosign-pin-watch workflow, which runs weekly and opens at most one issue per cosign version."

gh api -X POST "repos/$REPO/issues" -f title="$title" -f body="$body" --jq '.html_url' >/dev/null ||
  fail "Couldn't open the issue."
echo "Opened an issue: $title"
