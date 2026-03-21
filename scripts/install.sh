#!/usr/bin/env bash
# install.sh — One-shot setup script for Pi Audio Bridge on Raspberry Pi 5
#
# Usage:
#   git clone https://github.com/scottshotgg/pi_audio_bridge.git
#   cd pi_audio_bridge
#   bash scripts/install.sh
#
# What this does:
#   1. Installs system dependencies (PipeWire, BlueZ, Python)
#   2. Installs the Python package and CLI entry points
#   3. Creates the .env file from .env.example (if missing)

set -euo pipefail

echo "=== Pi Audio Bridge — Installer ==="
echo ""

# ── 1. System dependencies ──────────────────────────────────────────
echo "[1/4] Installing system dependencies..."
sudo apt-get update -qq
sudo apt-get install -y \
    python3 python3-pip python3-venv \
    pipewire pipewire-audio-client-libraries \
    wireplumber \
    bluez bluetooth \
    libportaudio2

echo "      System dependencies installed."

# ── 2. Python virtual environment ──────────────────────────────────
echo "[2/4] Setting up Python virtual environment..."
python3 -m venv .venv
# shellcheck disable=SC1091
source .venv/bin/activate
pip install --upgrade pip -q

# ── 3. Install package ──────────────────────────────────────────────
echo "[3/4] Installing pi-audio-bridge..."
pip install -e ".[whisper]" -q
echo "      Installed. Entry points available: audio-bridge, audio-recorder, audio-transcribe"

# ── 4. Environment file ─────────────────────────────────────────────
echo "[4/4] Setting up environment..."
if [ ! -f .env ]; then
    cp .env.example .env
    echo "      Created .env from .env.example — add your API keys before running!"
else
    echo "      .env already exists, skipping."
fi

echo ""
echo "=== Installation complete! ==="
echo ""
echo "Next steps:"
echo "  1. Edit .env and add your ANTHROPIC_API_KEY (and OPENAI_API_KEY if needed)"
echo "  2. Pair your Bluetooth earphones:  bluetoothctl"
echo "  3. Activate the virtual environment: source .venv/bin/activate"
echo "  4. Start the bridge:                audio-bridge"
echo "  5. In another terminal, record:     audio-recorder start"
echo "  6. Stop and transcribe:             audio-recorder stop && audio-transcribe"
echo ""
echo "  To install as a systemd service, run: bash scripts/setup_service.sh"
