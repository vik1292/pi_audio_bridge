#!/usr/bin/env python3
"""
bridge.py — Core Audio Router for Raspberry Pi 5
=================================================
Discovers USB audio adapter and Bluetooth earphones, creates PipeWire
loopbacks for bidirectional audio passthrough, and monitors connections.

Usage:
    audio-bridge                  # Run interactively (after pip install)
    python -m pi_audio_bridge.bridge
    python -m pi_audio_bridge.bridge --daemon

Requirements:
    - PipeWire + WirePlumber installed and running
    - BlueZ installed, earphones already paired and trusted
    - USB audio adapter plugged in
"""

import subprocess
import json
import time
import signal
import sys
import logging
import argparse
import re
from pathlib import Path
from dataclasses import dataclass
from typing import Optional

# ── Configuration ──────────────────────────────────────────────────
CONFIG = {
    "bt_reconnect_interval": 10,     # seconds between reconnect attempts
    "health_check_interval": 5,      # seconds between connection checks
    "loopback_latency_ms": 50,       # target latency for pw-loopback
    "log_file": Path.home() / "audio-bridge" / "bridge.log",
    "recordings_dir": Path.home() / "recordings",
}

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[
        logging.StreamHandler(),
        logging.FileHandler(CONFIG["log_file"], mode="a"),
    ],
)
log = logging.getLogger("audio_bridge")


@dataclass
class AudioDevice:
    """Represents a PipeWire/PulseAudio audio device."""
    name: str
    device_type: str  # "source" or "sink"
    node_name: str


class AudioBridge:
    """Manages Bluetooth and USB audio routing via PipeWire loopbacks."""

    def __init__(self):
        self.usb_source: Optional[AudioDevice] = None  # USB mic-in (captures PC audio)
        self.usb_sink: Optional[AudioDevice] = None     # USB headphone-out (sends your voice to PC)
        self.bt_source: Optional[AudioDevice] = None    # BT earphone mic (your voice)
        self.bt_sink: Optional[AudioDevice] = None      # BT earphone speaker (caller's voice)
        self.loopback_pids: list[int] = []
        self.running = False

    # ── Device Discovery ──────────────────────────────────────────

    def _run_pactl(self, *args) -> str:
        """Run a pactl command and return stdout."""
        result = subprocess.run(
            ["pactl", *args],
            capture_output=True, text=True, timeout=10
        )
        return result.stdout.strip()

    def _find_devices(self, device_type: str) -> list[dict]:
        """List PipeWire sources or sinks as structured data."""
        raw = self._run_pactl("list", "short",
                              "sources" if device_type == "source" else "sinks")
        devices = []
        for line in raw.splitlines():
            parts = line.split("\t")
            if len(parts) >= 2:
                devices.append({
                    "id": parts[0],
                    "name": parts[1],
                    "type": device_type,
                })
        return devices

    def discover_usb_audio(self) -> bool:
        """Find the USB audio adapter's source (mic-in) and sink (headphone-out)."""
        sources = self._find_devices("source")
        sinks = self._find_devices("sink")

        for s in sources:
            if "usb" in s["name"].lower() and "monitor" not in s["name"].lower():
                self.usb_source = AudioDevice(
                    name=s["name"], device_type="source", node_name=s["name"]
                )
                log.info(f"Found USB source (mic-in): {s['name']}")
                break

        for s in sinks:
            if "usb" in s["name"].lower():
                self.usb_sink = AudioDevice(
                    name=s["name"], device_type="sink", node_name=s["name"]
                )
                log.info(f"Found USB sink (headphone-out): {s['name']}")
                break

        return self.usb_source is not None and self.usb_sink is not None

    def discover_bluetooth(self) -> bool:
        """Find paired Bluetooth earphone source and sink."""
        sources = self._find_devices("source")
        sinks = self._find_devices("sink")

        for s in sources:
            if "bluez" in s["name"].lower():
                self.bt_source = AudioDevice(
                    name=s["name"], device_type="source", node_name=s["name"]
                )
                log.info(f"Found BT source (earphone mic): {s['name']}")
                break

        for s in sinks:
            if "bluez" in s["name"].lower():
                self.bt_sink = AudioDevice(
                    name=s["name"], device_type="sink", node_name=s["name"]
                )
                log.info(f"Found BT sink (earphone speaker): {s['name']}")
                break

        return self.bt_source is not None and self.bt_sink is not None

    # ── Bluetooth Connection ──────────────────────────────────────

    def get_paired_bt_devices(self) -> list[str]:
        """Get list of paired Bluetooth device MAC addresses."""
        result = subprocess.run(
            ["bluetoothctl", "devices", "Paired"],
            capture_output=True, text=True, timeout=10
        )
        macs = []
        for line in result.stdout.splitlines():
            match = re.search(r"([0-9A-Fa-f:]{17})", line)
            if match:
                macs.append(match.group(1))
        return macs

    def connect_bluetooth(self) -> bool:
        """Attempt to connect to the first paired BT audio device."""
        macs = self.get_paired_bt_devices()
        if not macs:
            log.warning("No paired Bluetooth devices found.")
            return False

        for mac in macs:
            log.info(f"Attempting BT connection to {mac}...")
            result = subprocess.run(
                ["bluetoothctl", "connect", mac],
                capture_output=True, text=True, timeout=15
            )
            if "Connection successful" in result.stdout:
                log.info(f"Connected to {mac}")
                time.sleep(2)  # Give PipeWire time to register the device
                return True
            else:
                log.warning(f"Failed to connect to {mac}: {result.stdout}")

        return False

    # ── Loopback Creation ─────────────────────────────────────────

    def create_loopbacks(self) -> bool:
        """Create bidirectional PipeWire loopbacks."""
        if not all([self.usb_source, self.usb_sink, self.bt_source, self.bt_sink]):
            log.error("Cannot create loopbacks: not all devices discovered.")
            return False

        self.kill_loopbacks()
        latency = CONFIG["loopback_latency_ms"]

        # Path 1: PC audio -> Earphones
        #   USB mic-in (captures what PC sends) -> BT sink (earphone speaker)
        p1 = subprocess.Popen([
            "pw-loopback",
            f"--capture-props=node.target={self.usb_source.node_name}",
            f"--playback-props=node.target={self.bt_sink.node_name}",
            f"--capture-props=node.latency={latency}/1000",
        ])
        self.loopback_pids.append(p1.pid)
        log.info(f"Loopback Path 1 (PC->Earphones) PID: {p1.pid}")

        # Path 2: Earphone mic -> PC
        #   BT source (earphone mic) -> USB sink (headphone-out, which feeds PC mic-in)
        p2 = subprocess.Popen([
            "pw-loopback",
            f"--capture-props=node.target={self.bt_source.node_name}",
            f"--playback-props=node.target={self.usb_sink.node_name}",
            f"--capture-props=node.latency={latency}/1000",
        ])
        self.loopback_pids.append(p2.pid)
        log.info(f"Loopback Path 2 (Earphones->PC) PID: {p2.pid}")

        return True

    def kill_loopbacks(self):
        """Terminate existing loopback processes."""
        for pid in self.loopback_pids:
            try:
                subprocess.run(["kill", str(pid)], capture_output=True, timeout=5)
                log.info(f"Killed loopback PID {pid}")
            except Exception:
                pass
        self.loopback_pids.clear()

    # ── Health Monitoring ─────────────────────────────────────────

    def check_bt_connected(self) -> bool:
        """Check if Bluetooth earphones are still connected."""
        result = subprocess.run(
            ["bluetoothctl", "info"],
            capture_output=True, text=True, timeout=10
        )
        return "Connected: yes" in result.stdout

    def health_check(self) -> bool:
        """Verify all connections are alive."""
        if not self.check_bt_connected():
            log.warning("BT earphones disconnected!")
            return False

        # Verify loopback processes are still running
        for pid in self.loopback_pids:
            try:
                subprocess.run(["kill", "-0", str(pid)],
                               capture_output=True, check=True, timeout=5)
            except subprocess.CalledProcessError:
                log.warning(f"Loopback PID {pid} is dead!")
                return False

        return True

    # ── Main Loop ─────────────────────────────────────────────────

    def start(self):
        """Main startup sequence."""
        self.running = True
        CONFIG["recordings_dir"].mkdir(parents=True, exist_ok=True)
        CONFIG["log_file"].parent.mkdir(parents=True, exist_ok=True)

        log.info("=" * 50)
        log.info("Pi Audio Bridge starting...")
        log.info("=" * 50)

        # Step 1: Find USB audio
        log.info("Discovering USB audio adapter...")
        for attempt in range(10):
            if self.discover_usb_audio():
                break
            log.info(f"USB audio not found (attempt {attempt+1}/10), retrying...")
            time.sleep(2)
        else:
            log.error("USB audio adapter not found. Is it plugged in?")
            sys.exit(1)

        # Step 2: Connect Bluetooth
        log.info("Connecting Bluetooth earphones...")
        for attempt in range(5):
            if self.connect_bluetooth():
                break
            log.info(f"BT connect failed (attempt {attempt+1}/5), retrying in "
                     f"{CONFIG['bt_reconnect_interval']}s...")
            time.sleep(CONFIG["bt_reconnect_interval"])

        # Step 3: Discover BT audio devices
        log.info("Discovering Bluetooth audio devices...")
        for attempt in range(10):
            if self.discover_bluetooth():
                break
            log.info(f"BT audio not found (attempt {attempt+1}/10), retrying...")
            time.sleep(2)
        else:
            log.error("Bluetooth audio devices not found. Are earphones connected?")
            sys.exit(1)

        # Step 4: Create loopbacks
        log.info("Creating audio loopbacks...")
        if not self.create_loopbacks():
            log.error("Failed to create loopbacks.")
            sys.exit(1)

        log.info("Audio bridge is ACTIVE. Ctrl+C to stop.")
        log.info(f"  USB source:  {self.usb_source.name}")
        log.info(f"  USB sink:    {self.usb_sink.name}")
        log.info(f"  BT source:   {self.bt_source.name}")
        log.info(f"  BT sink:     {self.bt_sink.name}")

        # Step 5: Monitor loop
        while self.running:
            time.sleep(CONFIG["health_check_interval"])
            if not self.health_check():
                log.warning("Health check failed. Attempting recovery...")
                self.kill_loopbacks()
                time.sleep(2)

                if not self.check_bt_connected():
                    self.connect_bluetooth()
                    time.sleep(3)
                    self.discover_bluetooth()

                self.create_loopbacks()
                log.info("Recovery attempt complete.")

    def stop(self):
        """Clean shutdown."""
        log.info("Shutting down audio bridge...")
        self.running = False
        self.kill_loopbacks()
        log.info("Audio bridge stopped.")


def main():
    parser = argparse.ArgumentParser(description="Pi Audio Bridge")
    parser.add_argument("--daemon", action="store_true",
                        help="Run in background mode")
    args = parser.parse_args()

    bridge = AudioBridge()

    def signal_handler(sig, frame):
        bridge.stop()
        sys.exit(0)

    signal.signal(signal.SIGINT, signal_handler)
    signal.signal(signal.SIGTERM, signal_handler)

    bridge.start()


if __name__ == "__main__":
    main()
