#!/usr/bin/env bash
# setup_service.sh — Install audio-bridge as a systemd user service
#
# Usage (after running install.sh):
#   bash scripts/setup_service.sh
#
# The bridge will then auto-start on login and restart on failure.

set -euo pipefail

SYSTEMD_USER_DIR="$HOME/.config/systemd/user"

echo "=== Pi Audio Bridge — Service Setup ==="
echo ""

# Ensure lingering is enabled so services survive logout
if command -v loginctl &>/dev/null; then
    loginctl enable-linger "$(whoami)" 2>/dev/null || true
fi

# Copy service files
mkdir -p "$SYSTEMD_USER_DIR"
cp systemd/audio-bridge.service   "$SYSTEMD_USER_DIR/"
cp systemd/audio-recorder.service "$SYSTEMD_USER_DIR/"

# Reload and enable
systemctl --user daemon-reload
systemctl --user enable audio-bridge
echo "audio-bridge service enabled."

echo ""
echo "=== Service setup complete! ==="
echo ""
echo "Commands:"
echo "  systemctl --user start   audio-bridge      # start bridge now"
echo "  systemctl --user stop    audio-bridge      # stop bridge"
echo "  systemctl --user status  audio-bridge      # check status"
echo "  journalctl --user -u audio-bridge -f       # live logs"
echo ""
echo "  systemctl --user start   audio-recorder    # start recording"
echo "  systemctl --user stop    audio-recorder    # stop and save WAV"
