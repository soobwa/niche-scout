#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "$SCRIPT_DIR/_env.sh"

if [[ $# -lt 1 ]]; then
  echo "Usage: scan.sh <topic> [--sources hackernews,github,gitlab,npm,devto,stackoverflow] [--limit N]" >&2
  exit 2
fi

exec "$NICHE_SCOUT_DIR/venv/bin/python" niche_scout_cli.py --format md --save-report scan "$@"
