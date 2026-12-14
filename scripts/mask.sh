#!/usr/bin/env bash
# Mask the CI token and every variable vaast.yml references, before anything
# else runs, so none of them can show up in the job log.
#
# Env: VAAST_CI_TOKEN, VAAST_CONFIG. Never prints a value except inside an
# ::add-mask:: command, which the runner swallows.
set -euo pipefail

mask_value() {
  # One mask per line: the runner matches masks line by line, so a
  # multi-line secret masked in one piece wouldn't hide anything.
  local line
  while IFS= read -r line || [ -n "$line" ]; do
    line="${line%$'\r'}"
    # Lines under 4 characters aren't masked: masking "1" or "on" would
    # blank them out of the whole log. vaast refuses secrets under 8
    # characters, and values that come from secrets.* are masked by the
    # runner whatever their length.
    if [ "${#line}" -ge 4 ]; then
      printf '::add-mask::%s\n' "$line"
    fi
  done <<<"$1"
}

if [ -n "${VAAST_CI_TOKEN:-}" ]; then
  mask_value "$VAAST_CI_TOKEN"
fi

config="${VAAST_CONFIG:-vaast.yml}"
if [ ! -f "$config" ]; then
  # The scan reports a missing config itself (exit 2); nothing to mask yet.
  exit 0
fi

# vaast expands ${NAME} in a target's url and auth fields. I mask every name
# the file mentions, not only the ones in those fields: a URL like
# ${PREVIEW_URL} ends up as *** in the log, which is a fair price for not
# parsing YAML in bash. Names follow vaast's rule: [A-Za-z_][A-Za-z0-9_]*.
names="$(grep -oE '\$\{[A-Za-z_][A-Za-z0-9_]*\}' -- "$config" | sed -E 's/^\$\{(.*)\}$/\1/' | sort -u || true)"
for name in $names; do
  value="${!name:-}"
  if [ -n "$value" ]; then
    mask_value "$value"
  fi
done
