#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
UNIT_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"

mkdir -p "$UNIT_DIR"
cp "$SCRIPT_DIR/../systemd/niche-scout-weekly.service" "$UNIT_DIR/niche-scout-weekly.service"
cp "$SCRIPT_DIR/../systemd/niche-scout-weekly.timer" "$UNIT_DIR/niche-scout-weekly.timer"

systemctl --user daemon-reload
systemctl --user enable --now niche-scout-weekly.timer
systemctl --user list-timers niche-scout-weekly.timer --no-pager
