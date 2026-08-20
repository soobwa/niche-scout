#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "$SCRIPT_DIR/_env.sh"

if [[ $# -lt 1 ]]; then
  echo "Usage: watch.sh <topic> [--sources hackernews,github,gitlab,npm,devto,stackoverflow] [--priority N]" >&2
  exit 2
fi

exec "$NICHE_SCOUT_DIR/venv/bin/python" niche_scout_cli.py --format md watch "$@"
