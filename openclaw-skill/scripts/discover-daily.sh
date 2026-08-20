#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "$SCRIPT_DIR/_env.sh"

exec "$NICHE_SCOUT_DIR/venv/bin/python" niche_scout_cli.py \
  --format md --save-report discover-daily "$@"
