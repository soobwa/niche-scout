#!/usr/bin/env bash
set -euo pipefail

UNIT_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
SOURCE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)/systemd"

mkdir -p "$UNIT_DIR"
cp "$SOURCE_DIR/niche-scout-daily.service" "$UNIT_DIR/niche-scout-daily.service"
cp "$SOURCE_DIR/niche-scout-daily.timer" "$UNIT_DIR/niche-scout-daily.timer"

systemctl --user daemon-reload
systemctl --user enable --now niche-scout-daily.timer
systemctl --user list-timers niche-scout-daily.timer --no-pager
