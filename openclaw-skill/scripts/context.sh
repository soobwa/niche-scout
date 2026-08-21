#!/usr/bin/env bash
set -euo pipefail

source "$(dirname "$0")/_env.sh"

candidate_id="${1:?Usage: context.sh <candidate_id>}"
exec "$PYTHON" "$NICHE_SCOUT_DIR/niche_scout_cli.py" --format md context "$candidate_id"
