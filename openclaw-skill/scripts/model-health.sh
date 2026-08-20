#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
NICHE_SCOUT_DIR="${NICHE_SCOUT_DIR:-/root/niche-scout}"
cd "$NICHE_SCOUT_DIR"

"$NICHE_SCOUT_DIR/venv/bin/python" model_rotation.py "$@"

# Re-load the route selected above and gradually drain old heuristic fallbacks.
source "$SCRIPT_DIR/_env.sh"
"$NICHE_SCOUT_DIR/venv/bin/python" niche_scout_cli.py retry-classifications --limit 10
