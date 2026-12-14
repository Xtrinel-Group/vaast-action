#!/usr/bin/env bash
# Post or update the VAAST comment on the pull request. The work is in
# comment.py; see there for the env it reads. -I keeps python from loading
# modules out of the checked-out workspace.
set -euo pipefail
exec python3 -I "$GITHUB_ACTION_PATH/scripts/comment.py"
