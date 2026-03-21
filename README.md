# Pi Audio Bridge

A three-stage pipeline for Raspberry Pi 5 that routes USB and Bluetooth audio, records dual-channel meetings, and produces AI-generated transcripts and summaries.

```
USB Adapter ──┐                 ┌── audio-bridge   (PipeWire loopbacks)
              ├── Pi 5 ─────────┤── audio-recorder (stereo WAV + metadata)
BT Earphones ─┘                 └── audio-transcribe (Whisper + Claude/GPT)
```

## What it does

| Component | Description |
|---|---|
| `audio-bridge` | Routes audio bidirectionally between a USB adapter and Bluetooth earphones via PipeWire loopbacks. Monitors connections and auto-recovers. |
| `audio-recorder` | Records both audio streams simultaneously into a stereo WAV — left channel = remote caller (USB), right = your voice (BT mic). |
| `audio-transcribe` | Transcribes WAV files with Whisper (local or cloud) and summarizes with Claude or GPT-4o. |

## Hardware requirements

- Raspberry Pi 5
- USB audio adapter (with mic-in and headphone-out)
- Bluetooth earphones (paired and trusted in BlueZ)

## Quick start

```bash
git clone https://github.com/scottshotgg/pi_audio_bridge.git
cd pi_audio_bridge
bash scripts/install.sh
```

Then add your API keys to `.env`:

```bash
cp .env.example .env
nano .env   # fill in ANTHROPIC_API_KEY and/or OPENAI_API_KEY
```

Activate the environment and start:

```bash
source .venv/bin/activate

# Terminal 1 — start the audio bridge
audio-bridge

# Terminal 2 — record a meeting
audio-recorder start
# ... meeting happens ...
audio-recorder stop

# Terminal 2 — transcribe and summarize
audio-transcribe
```

## Installation

### System dependencies

```bash
sudo apt-get update
sudo apt-get install -y \
    python3 python3-pip python3-venv \
    pipewire pipewire-audio-client-libraries wireplumber \
    bluez bluetooth \
    libportaudio2
```

### Python package

```bash
# Core (cloud transcription only):
pip install -e .

# With local Whisper transcription (~1 GB model download on first run):
pip install -e ".[whisper]"

# With GPIO button support:
pip install -e ".[gpio]"
```

### Bluetooth pairing (one-time)

```bash
bluetoothctl
> power on
> scan on
> pair <MAC>
> trust <MAC>
> connect <MAC>
> exit
```

## Usage

### Audio bridge

```bash
audio-bridge               # interactive (Ctrl+C to stop)
audio-bridge --daemon      # background mode
```

The bridge creates two PipeWire loopbacks:
- **Path 1:** USB mic-in → BT earphone speaker (you hear the caller)
- **Path 2:** BT earphone mic → USB headphone-out (caller hears you)

Health checks run every 5 seconds; disconnections trigger automatic reconnection.

### Recorder

```bash
audio-recorder devices             # list detected audio devices
audio-recorder start               # begin recording
audio-recorder status              # check if recording
audio-recorder stop                # stop and save

# Override device indices if auto-detection fails:
audio-recorder start --device-usb 2 --device-bt 5

# Hardware button (GPIO pin 17, Pi 5 gpiochip4):
audio-recorder --gpio 17
```

Output files saved to `~/recordings/`:
- `meeting_YYYYMMDD_HHMMSS.wav` — stereo WAV (left=caller, right=you)
- `meeting_YYYYMMDD_HHMMSS.json` — metadata (duration, sample rate, channel map)

### Transcribe

```bash
audio-transcribe                              # process latest recording
audio-transcribe ~/recordings/meeting.wav    # specific file
audio-transcribe --all                        # all unprocessed recordings
audio-transcribe --engine cloud               # use OpenAI Whisper API
audio-transcribe --provider openai            # use GPT-4o instead of Claude
audio-transcribe --summary-template action_items
audio-transcribe --no-summary                 # transcribe only
audio-transcribe --list-templates             # show all templates
```

**Summary templates:**

| Template | Description |
|---|---|
| `default` | Full meeting notes: summary, key points, decisions, action items, questions |
| `action_items` | Extracted tasks with owners, deadlines, and priorities |
| `executive_brief` | One-paragraph C-level summary |
| `consulting_notes` | Situation / Findings / Implications / Next Steps / Risks |

Transcripts saved to `~/transcripts/meeting_YYYYMMDD_HHMMSS.md`.

## Running as a service

Install the systemd user services for automatic startup:

```bash
bash scripts/setup_service.sh
```

Then:

```bash
systemctl --user start  audio-bridge       # start bridge
systemctl --user start  audio-recorder     # start recording
systemctl --user stop   audio-recorder     # stop and save WAV
journalctl --user -u audio-bridge -f       # live logs
```

## Environment variables

| Variable | Required for |
|---|---|
| `ANTHROPIC_API_KEY` | Claude summarization (default provider) |
| `OPENAI_API_KEY` | Cloud Whisper transcription and/or GPT-4o summarization |

Load from `.env`:

```bash
set -a && source .env && set +a
```

## Project structure

```
pi_audio_bridge/
├── src/pi_audio_bridge/
│   ├── bridge.py        # AudioBridge class — PipeWire loopback management
│   ├── recorder.py      # DualChannelRecorder class — stereo WAV capture
│   └── transcribe.py    # Transcriber + Summarizer classes — AI pipeline
├── systemd/
│   ├── audio-bridge.service
│   └── audio-recorder.service
├── scripts/
│   ├── install.sh       # one-shot setup for Raspberry Pi OS
│   └── setup_service.sh # install systemd user services
├── tests/
├── .env.example
├── pyproject.toml
└── requirements.txt
```

## Troubleshooting

**Bridge can't find USB device**
```bash
pactl list short sources   # look for a "usb" entry without "monitor"
pactl list short sinks
```

**No Bluetooth audio devices**
```bash
bluetoothctl info          # check Connected: yes
pactl list short sources   # look for "bluez" entry
```

**Recording device indices wrong**
```bash
audio-recorder devices     # see all detected devices with indices
audio-recorder start --device-usb 2 --device-bt 5
```

**Whisper not installed / slow**

Use cloud transcription as a fallback:
```bash
audio-transcribe --engine cloud
```

Or install locally (downloads ~150 MB for `base` model):
```bash
pip install openai-whisper
```

## License

MIT — see [LICENSE](LICENSE).
