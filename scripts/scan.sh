#!/usr/bin/env bash
# Run the verified vaast binary and pass its exit code through.
#
# Env: VAAST_BIN, VAAST_CI_TOKEN, VAAST_API_BASE, VAAST_CONFIG, VAAST_PROFILE,
# VAAST_FAIL_ON, RUNNER_TEMP. vaast reads the token and API base from the
# environment, so neither ever appears on a command line.
set -euo pipefail

[ -x "${VAAST_BIN:-}" ] || { echo "::error title=VAAST::vaast binary missing; the install step didn't finish."; exit 2; }

# Reports go to a new, empty directory outside the workspace. The comment
# step posts pr-comment.md from here, so a pr-comment.md committed in the
# pull request can never be mistaken for vaast's.
report_dir="$(mktemp -d "${RUNNER_TEMP:-/tmp}/vaast-report.XXXXXXXX")"
printf 'report-dir=%s\n' "$report_dir" >>"$GITHUB_OUTPUT"

args=(scan --config "${VAAST_CONFIG:-vaast.yml}" --profile "${VAAST_PROFILE:-pr}" --out-dir "$report_dir")
if [ -n "${VAAST_FAIL_ON:-}" ]; then
  args+=(--fail-on "$VAAST_FAIL_ON")
fi

# Target responses end up in vaast's output, and a target could answer with
# a workflow command (::add-mask::, ::error::, ...). Stopping command
# processing for the run means the runner treats all of it as plain text.
# Masks registered earlier still apply.
stop="vaast-$(od -An -N16 -tx1 /dev/urandom | tr -d ' \n')"
printf '::stop-commands::%s\n' "$stop"
set +e
"$VAAST_BIN" "${args[@]}"
code=$?
set -e
printf '::%s::\n' "$stop"

printf 'exit-code=%s\n' "$code" >>"$GITHUB_OUTPUT"
exit "$code"
