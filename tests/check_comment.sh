#!/usr/bin/env bash
# Used by the self-test: there's exactly one VAAST comment by
# github-actions[bot] on this pull request, it's for this commit, and it
# contains the text given as $1.
#
# Env: GH_TOKEN, GITHUB_REPOSITORY, PR_NUMBER, HEAD_SHA.
set -euo pipefail

want="$1"
ids="$(gh api --paginate "repos/$GITHUB_REPOSITORY/issues/$PR_NUMBER/comments" \
  --jq '.[] | select(.user.login == "github-actions[bot]" and (.body | startswith("<!-- vaast-pipelines -->"))) | .id')"
count="$(grep -c . <<<"$ids" || true)"
if [ "$count" != 1 ]; then
  echo "FAIL want exactly one VAAST comment, found $count"
  exit 1
fi
body="$(gh api "repos/$GITHUB_REPOSITORY/issues/comments/$ids" --jq .body)"
for text in "$want" "${HEAD_SHA:0:7}"; do
  if ! grep -qF -- "$text" <<<"$body"; then
    echo "FAIL the comment doesn't contain '$text':"
    printf '%s\n' "$body"
    exit 1
  fi
done
echo "ok   one VAAST comment, for ${HEAD_SHA:0:7}, containing '$want'"
