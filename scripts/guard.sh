#!/usr/bin/env bash
# Decide whether this run may scan, before anything is downloaded.
#
# Env (all set by action.yml from contexts and inputs, never from the
# caller's environment): HAS_TOKEN, VAAST_CONFIG, FORK_BEHAVIOR, COMMENT,
# API_BASE, EVENT_NAME, ACTOR, PR_HEAD_SHA, PR_HEAD_REPO, PR_BASE_REPO,
# RUNNER_OS_NAME, RUNNER_ARCH_NAME, TEST_HOOK_ACTIVE.
#
# Writes skip, target and api-base to $GITHUB_OUTPUT. Exit 2 is a refused
# or misconfigured run and 3 a missing token, the same codes vaast uses.
set -euo pipefail

PROD_API_BASE="https://api.xtrinel.com"

fail() {
  printf '::error title=VAAST::%s\n' "$2"
  exit "$1"
}

out() {
  printf '%s=%s\n' "$1" "$2" >>"$GITHUB_OUTPUT"
}

test_hook=false
if [ "${TEST_HOOK_ACTIVE:-}" = "true" ]; then
  test_hook=true
fi

case "${FORK_BEHAVIOR:-}" in
  skip | fail) ;;
  *) fail 2 "fork-behavior must be skip or fail, not '${FORK_BEHAVIOR:-}'" ;;
esac

case "${COMMENT:-}" in
  true | false) ;;
  *) fail 2 "comment must be true or false, not '${COMMENT:-}'" ;;
esac

# Linux only for now: the CLI ships as static musl binaries.
if [ "${RUNNER_OS_NAME:-}" != "Linux" ]; then
  fail 2 "This action runs on Linux runners only (this runner is ${RUNNER_OS_NAME:-unknown}). Use the vaast container image on other systems."
fi
case "${RUNNER_ARCH_NAME:-}" in
  X64) target=x86_64-unknown-linux-musl ;;
  ARM64) target=aarch64-unknown-linux-musl ;;
  *) fail 2 "Unsupported runner architecture '${RUNNER_ARCH_NAME:-unknown}' (X64 and ARM64 are supported)." ;;
esac

# The token goes to api-base, so I only let it go to Xtrinel's API.
api_base="${API_BASE:-}"
api_base="${api_base%/}"
if [ "$api_base" != "$PROD_API_BASE" ]; then
  if [ "$test_hook" = true ] && [[ "$api_base" =~ ^https?://[A-Za-z0-9.:-]+$ ]]; then
    :
  else
    fail 2 "api-base must be $PROD_API_BASE (got '${API_BASE:-}'); the CI token is only ever sent there."
  fi
fi

# pull_request_target runs with the base repo's secrets. If the pull
# request's own code is checked out, its vaast.yml decides where requests
# (and your target secrets) go, so I refuse. I look at the commit that's
# actually checked out, not at what the workflow says it checked out.
if [ "${EVENT_NAME:-}" = "pull_request_target" ]; then
  head_sha="${PR_HEAD_SHA:-}"
  [[ "$head_sha" =~ ^[0-9a-f]{40}$ ]] || fail 2 "pull_request_target without a pull request head SHA; refusing to scan."
  config_dir="$(dirname -- "${VAAST_CONFIG:-vaast.yml}")"
  for dir in "${GITHUB_WORKSPACE:-.}" "$config_dir"; do
    checked_out="$(git -C "$dir" rev-parse --verify -q "HEAD^{commit}" 2>/dev/null)" ||
      fail 2 "pull_request_target: can't tell which commit is checked out in '$dir'; refusing to scan."
    # A merge ref (refs/pull/N/merge) has the head as a parent and carries
    # the same untrusted code. Parent lines are readable in shallow clones.
    parents="$(git -C "$dir" cat-file -p "$checked_out" | sed -n 's/^parent //p')"
    if [ "$checked_out" = "$head_sha" ] || grep -qx -- "$head_sha" <<<"$parents"; then
      fail 2 "pull_request_target with the pull request's code checked out. That would run the PR's vaast.yml with your secrets, so this action refuses. Use 'on: pull_request' instead."
    fi
  done
fi

if [ "${HAS_TOKEN:-}" != "true" ]; then
  why=""
  if [ "${ACTOR:-}" = "dependabot[bot]" ]; then
    why="Dependabot pull requests don't get repository secrets"
  elif [ "${EVENT_NAME:-}" = "pull_request" ] && [ -n "${PR_HEAD_REPO:-}" ] && [ "${PR_HEAD_REPO:-}" != "${PR_BASE_REPO:-}" ]; then
    why="pull requests from forks don't get repository secrets"
  fi
  if [ -n "$why" ] && [ "$FORK_BEHAVIOR" = "skip" ]; then
    printf '::notice title=VAAST::Scan skipped: %s, so there is no VAAST CI token.\n' "$why"
    if [ -n "${GITHUB_STEP_SUMMARY:-}" ]; then
      {
        printf '### VAAST scan skipped\n\n'
        printf 'No VAAST CI token: %s. Nothing was scanned, so this is not a pass.\n' "$why"
        printf '%s\n' "Set \`fork-behavior: fail\` to fail these runs instead."
      } >>"$GITHUB_STEP_SUMMARY"
    fi
    out skip true
    exit 0
  fi
  if [ -n "$why" ]; then
    fail 3 "No VAAST CI token: $why (fork-behavior is fail)."
  fi
  fail 3 "No VAAST CI token. Pass it with 'ci-token: \${{ secrets.VAAST_CI_TOKEN }}'."
fi

out skip false
out target "$target"
out api-base "$api_base"
