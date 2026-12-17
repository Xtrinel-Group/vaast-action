#!/usr/bin/env bash
# Stands in for curl in the install tests, so I can make downloads fail
# without a network.
#
# Every call's URL is appended to $FAKE_CURL_LOG. $FAKE_CURL_RULES is a file
# of lines "GLOB OUTCOME...": the Nth call whose URL matches GLOB (counted
# from the log) gets the Nth outcome, and once the list runs out calls go
# to the real curl ($REAL_CURL). The first matching line wins. Outcomes:
#
#   ok        run the real curl
#   fail      exit 7 (couldn't connect) without writing anything
#   truncate  write the first half of the real response to -o, exit 18
#   corrupt   write the real response plus one extra byte, exit 0
set -uo pipefail

out=""
args=("$@")
for ((i = 0; i < ${#args[@]}; i++)); do
  if [ "${args[$i]}" = "-o" ]; then
    out="${args[$((i + 1))]}"
  fi
done
url="${args[$((${#args[@]} - 1))]}"

outcome="ok"
if [ -n "${FAKE_CURL_RULES:-}" ] && [ -f "$FAKE_CURL_RULES" ]; then
  while read -r glob outcomes; do
    [ -n "$glob" ] || continue
    # shellcheck disable=SC2053 # the glob is meant to match as a pattern
    [[ "$url" == $glob ]] || continue
    seen=0
    if [ -f "$FAKE_CURL_LOG" ]; then
      while IFS= read -r line; do
        # shellcheck disable=SC2053
        [[ "$line" == $glob ]] && seen=$((seen + 1))
      done <"$FAKE_CURL_LOG"
    fi
    read -r -a list <<<"$outcomes"
    if [ "$seen" -lt "${#list[@]}" ]; then
      outcome="${list[$seen]}"
    fi
    break
  done <"$FAKE_CURL_RULES"
fi
printf '%s\n' "$url" >>"$FAKE_CURL_LOG"

case "$outcome" in
  ok) exec "$REAL_CURL" "$@" ;;
  fail) exit 7 ;;
  truncate)
    "$REAL_CURL" "$@" || exit
    size="$(wc -c <"$out")"
    head -c "$((size / 2))" "$out" >"$out.half" && mv -f "$out.half" "$out"
    exit 18
    ;;
  corrupt)
    "$REAL_CURL" "$@" || exit
    printf 'x' >>"$out"
    exit 0
    ;;
  *)
    echo "fake_curl: unknown outcome '$outcome'" >&2
    exit 99
    ;;
esac
