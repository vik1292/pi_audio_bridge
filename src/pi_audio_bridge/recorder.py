#!/usr/bin/env python3
"""
recorder.py — Dual-Channel Meeting Recorder
============================================
Records both sides of a conversation simultaneously:
  - Channel 1 (Left):  USB mic-in  → caller's voice (from PC)
  - Channel 2 (Right): BT source   → your voice (from earphone mic)

Saves timestamped stereo WAV files to ~/recordings/.

Usage:
    audio-recorder start          # Start recording (after pip install)
    audio-recorder stop           # Stop recording (sends signal)
    audio-recorder status         # Check if recording is active
    audio-recorder devices        # List available audio devices

    # With GPIO button (optional hardware trigger):
    audio-recorder --gpio 17      # Toggle recording on button press

    # Or run as module:
    python -m pi_audio_bridge.recorder start

Requirements:
    pip install pi-audio-bridge
    PipeWire must be running with devices visible to pactl.
"""

import sounddevice as sd
import numpy as np
from scipy.io import wavfile
import subprocess
import time
import signal
import sys
import os
import json
import argparse
import logging
import threading
from pathlib import Path
from datetime import datetime

# ── Configuration ──────────────────────────────────────────────────
RECORDINGS_DIR = Path.home() / "recordings"
SAMPLE_RATE = 44100
CHANNELS_PER_DEVICE = 1       # Mono from each source
BLOCK_SIZE = 1024
PID_FILE = Path("/tmp/pi_recorder.pid")

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
log = logging.getLogger("recorder")


class DualChannelRecorder:
    """Records from two audio sources simultaneously into a stereo WAV."""

    def __init__(self):
        self.recording = False
        self.frames_usb: list[np.ndarray] = []
        self.frames_bt: list[np.ndarray] = []
        self.usb_device_idx: int | None = None
        self.bt_device_idx: int | None = None
        self.output_path: Path | None = None
        self.stream_usb = None
        self.stream_bt = None
        self._lock = threading.Lock()

    # ── Device Discovery ──────────────────────────────────────────

    def find_devices(self) -> bool:
        """Find USB and Bluetooth input device indices in sounddevice."""
        devices = sd.query_devices()

        for i, dev in enumerate(devices):
            name = dev["name"].lower()
            if dev["max_input_channels"] > 0:
                if "usb" in name and "monitor" not in name:
                    self.usb_device_idx = i
                    log.info(f"USB input device [{i}]: {dev['name']}")
                elif "bluez" in name or "bluetooth" in name:
                    self.bt_device_idx = i
                    log.info(f"BT input device [{i}]: {dev['name']}")

        if self.usb_device_idx is None:
            log.error("USB audio input device not found.")
            return False
        if self.bt_device_idx is None:
            log.warning("BT audio input not found. Will record USB only (mono).")

        return True

    def list_devices(self):
        """Print all available audio devices for debugging."""
        print("\n=== Available Audio Input Devices ===")
        devices = sd.query_devices()
        for i, dev in enumerate(devices):
            if dev["max_input_channels"] > 0:
                marker = ""
                name = dev["name"].lower()
                if "usb" in name and "monitor" not in name:
                    marker = " ← USB (caller audio)"
                elif "bluez" in name or "bluetooth" in name:
                    marker = " ← BT (your voice)"
                print(f"  [{i}] {dev['name']} "
                      f"(inputs: {dev['max_input_channels']}, "
                      f"rate: {dev['default_samplerate']}){marker}")
        print()

    # ── Recording ─────────────────────────────────────────────────

    def _usb_callback(self, indata, frames, time_info, status):
        """Callback for USB audio input stream."""
        if status:
            log.warning(f"USB stream status: {status}")
        with self._lock:
            if self.recording:
                self.frames_usb.append(indata[:, 0].copy())

    def _bt_callback(self, indata, frames, time_info, status):
        """Callback for Bluetooth audio input stream."""
        if status:
            log.warning(f"BT stream status: {status}")
        with self._lock:
            if self.recording:
                self.frames_bt.append(indata[:, 0].copy())

    def start_recording(self):
        """Begin dual-channel recording."""
        if self.recording:
            log.warning("Already recording.")
            return

        RECORDINGS_DIR.mkdir(parents=True, exist_ok=True)

        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        self.output_path = RECORDINGS_DIR / f"meeting_{timestamp}.wav"

        self.frames_usb.clear()
        self.frames_bt.clear()

        log.info(f"Starting recording → {self.output_path}")

        # Open USB input stream
        try:
            self.stream_usb = sd.InputStream(
                device=self.usb_device_idx,
                samplerate=SAMPLE_RATE,
                channels=CHANNELS_PER_DEVICE,
                blocksize=BLOCK_SIZE,
                callback=self._usb_callback,
            )
            self.stream_usb.start()
            log.info("USB input stream started.")
        except Exception as e:
            log.error(f"Failed to open USB stream: {e}")
            return

        # Open BT input stream (if available)
        if self.bt_device_idx is not None:
            try:
                self.stream_bt = sd.InputStream(
                    device=self.bt_device_idx,
                    samplerate=SAMPLE_RATE,
                    channels=CHANNELS_PER_DEVICE,
                    blocksize=BLOCK_SIZE,
                    callback=self._bt_callback,
                )
                self.stream_bt.start()
                log.info("BT input stream started.")
            except Exception as e:
                log.warning(f"Failed to open BT stream (recording USB only): {e}")

        self.recording = True

        # Write PID file for external stop commands
        PID_FILE.write_text(str(os.getpid()))

        log.info("Recording in progress... Press Ctrl+C or run 'audio-recorder stop'")

    def stop_recording(self) -> Path | None:
        """Stop recording and save the WAV file."""
        if not self.recording:
            log.warning("Not currently recording.")
            return None

        self.recording = False

        # Stop streams
        if self.stream_usb:
            self.stream_usb.stop()
            self.stream_usb.close()
            self.stream_usb = None

        if self.stream_bt:
            self.stream_bt.stop()
            self.stream_bt.close()
            self.stream_bt = None

        # Merge channels into stereo WAV
        usb_audio = np.concatenate(self.frames_usb) if self.frames_usb else np.array([])
        bt_audio = np.concatenate(self.frames_bt) if self.frames_bt else np.array([])

        if len(usb_audio) == 0:
            log.error("No USB audio captured.")
            return None

        # Pad shorter channel to match length
        if len(bt_audio) > 0:
            min_len = min(len(usb_audio), len(bt_audio))
            usb_audio = usb_audio[:min_len]
            bt_audio = bt_audio[:min_len]
            stereo = np.column_stack((usb_audio, bt_audio))
        else:
            stereo = usb_audio.reshape(-1, 1)

        # Normalize to int16 range
        max_val = np.max(np.abs(stereo))
        if max_val > 0:
            stereo = (stereo / max_val * 32767).astype(np.int16)
        else:
            stereo = stereo.astype(np.int16)

        wavfile.write(str(self.output_path), SAMPLE_RATE, stereo)

        duration = len(usb_audio) / SAMPLE_RATE
        channels = 2 if len(bt_audio) > 0 else 1
        log.info(f"Saved: {self.output_path}")
        log.info(f"  Duration: {duration:.1f}s | Channels: {channels} | "
                 f"Rate: {SAMPLE_RATE}Hz")

        # Also save a metadata JSON alongside the WAV
        meta = {
            "filename": self.output_path.name,
            "timestamp": datetime.now().isoformat(),
            "duration_seconds": round(duration, 1),
            "sample_rate": SAMPLE_RATE,
            "channels": channels,
            "channel_map": {
                "left": "caller_audio (USB mic-in from PC)",
                "right": "your_audio (BT earphone mic)" if channels == 2
                         else "n/a",
            },
        }
        meta_path = self.output_path.with_suffix(".json")
        meta_path.write_text(json.dumps(meta, indent=2))
        log.info(f"Metadata: {meta_path}")

        # Cleanup PID file
        if PID_FILE.exists():
            PID_FILE.unlink()

        return self.output_path


# ── GPIO Button Support (optional) ────────────────────────────────

def setup_gpio_toggle(recorder: DualChannelRecorder, pin: int):
    """Set up a physical button on the given GPIO pin to toggle recording."""
    try:
        import gpiod
        from gpiod.line import Direction, Edge, Bias

        chip = gpiod.Chip("/dev/gpiochip4")  # Pi 5 uses gpiochip4
        line_config = gpiod.LineSettings(
            direction=Direction.INPUT,
            edge_detection=Edge.FALLING,
            bias=Bias.PULL_UP,
            debounce_period=0.2,
        )
        req = chip.request_lines(
            consumer="recorder",
            config={pin: line_config},
        )
        log.info(f"GPIO button on pin {pin} ready. Press to toggle recording.")

        def monitor():
            while True:
                events = req.read_edge_events()
                for _ in events:
                    if recorder.recording:
                        recorder.stop_recording()
                    else:
                        recorder.start_recording()

        t = threading.Thread(target=monitor, daemon=True)
        t.start()

    except ImportError:
        log.warning("gpiod not installed. GPIO button disabled. "
                    "Install with: pip install gpiod")
    except Exception as e:
        log.warning(f"GPIO setup failed: {e}")


# ── CLI ───────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(description="Dual-Channel Meeting Recorder")
    parser.add_argument("action", nargs="?", default="start",
                        choices=["start", "stop", "status", "devices"],
                        help="Action to perform")
    parser.add_argument("--gpio", type=int, default=None,
                        help="GPIO pin for hardware toggle button")
    parser.add_argument("--device-usb", type=int, default=None,
                        help="Override USB device index")
    parser.add_argument("--device-bt", type=int, default=None,
                        help="Override BT device index")
    args = parser.parse_args()

    recorder = DualChannelRecorder()

    if args.action == "devices":
        recorder.list_devices()
        return

    if args.action == "status":
        if PID_FILE.exists():
            pid = int(PID_FILE.read_text())
            try:
                os.kill(pid, 0)
                print(f"Recording is ACTIVE (PID: {pid})")
            except ProcessLookupError:
                print("Recording is NOT active (stale PID file).")
                PID_FILE.unlink()
        else:
            print("Recording is NOT active.")
        return

    if args.action == "stop":
        if PID_FILE.exists():
            pid = int(PID_FILE.read_text())
            try:
                os.kill(pid, signal.SIGUSR1)
                print(f"Stop signal sent to PID {pid}.")
            except ProcessLookupError:
                print("Recorder process not found.")
                PID_FILE.unlink()
        else:
            print("No active recording found.")
        return

    # ── Start recording ──
    if not recorder.find_devices():
        log.error("Device discovery failed. Run 'audio-recorder devices' to debug.")
        sys.exit(1)

    # Allow manual overrides
    if args.device_usb is not None:
        recorder.usb_device_idx = args.device_usb
    if args.device_bt is not None:
        recorder.bt_device_idx = args.device_bt

    # Set up GPIO if requested
    if args.gpio is not None:
        setup_gpio_toggle(recorder, args.gpio)
    else:
        recorder.start_recording()

    # Handle signals
    def handle_stop(sig, frame):
        path = recorder.stop_recording()
        if path:
            print(f"\nRecording saved: {path}")
        sys.exit(0)

    signal.signal(signal.SIGINT, handle_stop)
    signal.signal(signal.SIGTERM, handle_stop)
    signal.signal(signal.SIGUSR1, handle_stop)

    # Keep alive
    while True:
        time.sleep(1)


if __name__ == "__main__":
    main()
