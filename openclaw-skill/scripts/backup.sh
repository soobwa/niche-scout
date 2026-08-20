#!/usr/bin/env bash
set -euo pipefail

NICHE_SCOUT_DIR="${NICHE_SCOUT_DIR:-/root/niche-scout}"
DB_PATH="${DB_PATH:-$NICHE_SCOUT_DIR/data/niche_scout.db}"
BACKUP_DIR="${NICHE_SCOUT_BACKUP_DIR:-$NICHE_SCOUT_DIR/data/backups}"
KEEP_DAYS="${NICHE_SCOUT_BACKUP_KEEP_DAYS:-14}"
PYTHON="$NICHE_SCOUT_DIR/venv/bin/python"

mkdir -p "$BACKUP_DIR"
"$PYTHON" - "$DB_PATH" "$BACKUP_DIR" <<'PY'
import sqlite3
import sys
from datetime import UTC, datetime
from pathlib import Path

source = Path(sys.argv[1])
target_dir = Path(sys.argv[2])
if not source.is_file():
    raise SystemExit(f"Database not found: {source}")
stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
temporary = target_dir / f"niche_scout-{stamp}.db.tmp"
target = target_dir / f"niche_scout-{stamp}.db"
with sqlite3.connect(source) as src, sqlite3.connect(temporary) as dst:
    src.backup(dst)
with sqlite3.connect(temporary) as check:
    result = check.execute("PRAGMA integrity_check").fetchone()[0]
if result != "ok":
    temporary.unlink(missing_ok=True)
    raise SystemExit(f"Backup integrity check failed: {result}")
temporary.replace(target)
print(target)
PY

find "$BACKUP_DIR" -type f -name 'niche_scout-*.db' -mtime "+$KEEP_DAYS" -delete

