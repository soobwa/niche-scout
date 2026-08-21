#!/usr/bin/env bash
set -euo pipefail

source "$(dirname "$0")/_env.sh"

candidate_id="${1:?Usage: confirm-evidence.sh <candidate_id> [notes]}"
shift
exec "$PYTHON" "$NICHE_SCOUT_DIR/niche_scout_cli.py" \
  --format md confirm-evidence "$candidate_id" --notes "$*"
