#!/usr/bin/env bash

# See: https://stackoverflow.com/questions/21691202/how-to-create-file-execute-mode-permissions-in-git-on-windows

set -euo pipefail

TARGET_FILE=${1:-}

if ! [[ -f "$TARGET_FILE" ]]; then
  echo "File does not exist: '$TARGET_FILE'"
  exit 1
fi

echo "Attempting to make '$TARGET_FILE' executable"
chmod +x "$TARGET_FILE"
git add --chmod=+x -- "$TARGET_FILE"

# Commit through a temporary index, leaving anything else that is staged alone. `git commit -- <file>`
# would too, but it drops the staged mode where git ignores file modes (core.fileMode=false).
TEMP_DIR="$(mktemp -d)"
trap 'rm -rf "$TEMP_DIR"' EXIT
export GIT_INDEX_FILE="$TEMP_DIR/index"
if git rev-parse --quiet --verify HEAD >/dev/null; then
  git read-tree HEAD
fi
git add --chmod=+x -- "$TARGET_FILE"
git commit -m "Updated permissions to make '$TARGET_FILE' executable"
