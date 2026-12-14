#!/usr/bin/env bash
# Run the verified vaast binary and pass its exit code through.
#
# Env: VAAST_BIN, VAAST_CI_TOKEN, VAAST_API_BASE, VAAST_CONFIG, VAAST_PROFILE,
# VAAST_FAIL_ON. vaast reads the token and API base from the environment, so
# neither ever appears on a command line.
set -euo pipefail

[ -x "${VAAST_BIN:-}" ] || { echo "::error title=VAAST::vaast binary missing; the install step didn't finish."; exit 2; }

args=(scan --config "${VAAST_CONFIG:-vaast.yml}" --profile "${VAAST_PROFILE:-pr}")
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
