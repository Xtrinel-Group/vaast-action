#!/usr/bin/env bash
# Checks a published release and moves the major tag (v1) to it.
#
# A release starts when someone publishes a GitHub Release for a tag like
# v1.2.3. That's the human step. This script then refuses the release
# unless:
#   - the tag is vX.Y.Z (or vX.Y.Z-pre for a pre-release),
#   - the tagged commit is on main,
#   - this repo's self-test passed on that commit (lint, unit, action),
#   - the default `version` in action.yml has a pin in versions/.
# For a full release it then moves vX forward to the tagged commit. It
# never moves vX backwards or sideways, and pre-releases don't move it.
#
# Env: TAG, PRERELEASE (true/false), REPO (owner/name), GH_TOKEN. Run from a
# checkout of the tagged commit.
set -euo pipefail

REQUIRED_CHECKS=(lint unit action)

fail() {
  printf '::error title=release::%s\n' "$1"
  exit 1
}

tag="${TAG:-}"
if [[ "$tag" =~ ^v([1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)(-[0-9A-Za-z.]+)?$ ]]; then
  major="v${BASH_REMATCH[1]}"
  pre="${BASH_REMATCH[4]}"
else
  fail "Tag '$tag' isn't vX.Y.Z or vX.Y.Z-pre."
fi
case "${PRERELEASE:-}" in
  true | false) ;;
  *) fail "PRERELEASE must be true or false." ;;
esac
# A -rc tag published as a full release (or the reverse) is almost always a
# slip of the checkbox, so I refuse both.
if [ -n "$pre" ] && [ "$PRERELEASE" != true ]; then
  fail "$tag has a pre-release suffix but wasn't published as a pre-release."
fi
if [ -z "$pre" ] && [ "$PRERELEASE" = true ]; then
  fail "$tag was published as a pre-release but has no pre-release suffix."
fi
[[ "${REPO:-}" =~ ^[A-Za-z0-9-]+/[A-Za-z0-9._-]+$ ]] || fail "REPO isn't owner/name."

# refs/tags/ so a branch with the same name can't stand in for the tag.
sha="$(gh api "repos/$REPO/commits/refs/tags/$tag" --jq .sha)"
[[ "$sha" =~ ^[0-9a-f]{40}$ ]] || fail "Couldn't resolve $tag to a commit."
head="$(git rev-parse HEAD)"
[ "$head" = "$sha" ] || fail "The checkout ($head) isn't the tagged commit ($sha)."

# On main: main is the tagged commit or ahead of it.
status="$(gh api "repos/$REPO/compare/$sha...main" --jq .status)"
case "$status" in
  identical | ahead) ;;
  *) fail "$tag ($sha) isn't on main (compare status: $status)." ;;
esac

# The self-test ran on that commit when it landed on main, and passed.
for check in "${REQUIRED_CHECKS[@]}"; do
  conclusion="$(gh api "repos/$REPO/commits/$sha/check-runs?check_name=$check&filter=latest" \
    --jq '[.check_runs[] | select(.app.slug == "github-actions")][0].conclusion // "missing"')"
  [ "$conclusion" = success ] || fail "Self-test check '$check' on $sha is '$conclusion', not success."
done

# The CLI version the action downloads by default must have a hash pin,
# or the release would fail for every user who doesn't set `version`.
default_version="$(sed -n '/^  version:$/,/^  [a-z-]*:$/p' action.yml | sed -n 's/^    default: *//p' | head -n 1)"
[[ "$default_version" =~ ^[0-9]+\.[0-9]+\.[0-9]+(-[0-9A-Za-z.]+)?$ ]] ||
  fail "Couldn't read the default CLI version from action.yml (got '$default_version')."
pin="versions/$default_version.json"
[ -f "$pin" ] || fail "action.yml defaults to vaast $default_version, but there's no $pin."
[ -f keys/vaast-cli-release.pub ] || fail "keys/vaast-cli-release.pub is missing."

summary() {
  if [ -n "${GITHUB_STEP_SUMMARY:-}" ]; then
    printf '%s\n' "$1" >>"$GITHUB_STEP_SUMMARY"
  fi
}

if [ "$PRERELEASE" = true ]; then
  echo "Pre-release $tag checked; $major not moved."
  summary "Pre-release \`$tag\` ($sha) checked. \`$major\` was not moved."
  exit 0
fi

# Move vX forward. If it exists, the new commit must be the same as it or
# ahead of it, so an old release can't be republished over a newer one.
# matching-refs is a prefix match (v1 also matches v1.2.3), so I pick the
# exact ref. It answers 200 with an empty list when there's no match, which
# keeps "doesn't exist" apart from "the API call failed".
current="$(gh api "repos/$REPO/git/matching-refs/tags/$major" \
  --jq ".[] | select(.ref == \"refs/tags/$major\") | .object.type + \" \" + .object.sha")"
if [ -z "$current" ]; then
  gh api -X POST "repos/$REPO/git/refs" -f "ref=refs/tags/$major" -f "sha=$sha" >/dev/null
  echo "Created $major at $sha."
else
  # An annotated tag would point at a tag object, not a commit. I only
  # ever create lightweight ones, so anything else was made by hand.
  [[ "$current" =~ ^commit\ ([0-9a-f]{40})$ ]] || fail "$major isn't a lightweight tag on a commit ('$current'); fix it by hand."
  current="${BASH_REMATCH[1]}"
  status="$(gh api "repos/$REPO/compare/$current...$sha" --jq .status)"
  case "$status" in
    identical)
      echo "$major is already at $sha."
      summary "\`$major\` already points at \`$tag\` ($sha)."
      exit 0
      ;;
    ahead) ;;
    *) fail "$tag ($sha) isn't ahead of $major ($current); refusing to move $major (compare status: $status)." ;;
  esac
  # force=false: GitHub also refuses anything but a fast-forward.
  gh api -X PATCH "repos/$REPO/git/refs/tags/$major" -f "sha=$sha" -F force=false >/dev/null
  echo "Moved $major from $current to $sha."
fi
summary "\`$major\` now points at \`$tag\` ($sha)."
