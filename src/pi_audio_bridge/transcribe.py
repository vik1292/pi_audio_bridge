#!/usr/bin/env python3
"""
transcribe.py — AI Transcription & Summarization
=================================================
Processes recorded WAV files through Whisper for transcription,
then sends the transcript to Claude or GPT for summarization.

Usage:
    audio-transcribe                           # Process latest recording
    audio-transcribe ~/recordings/meeting.wav  # Process specific file
    audio-transcribe --all                     # Process all unprocessed recordings
    audio-transcribe --engine cloud            # Force cloud transcription
    audio-transcribe --summary-template action_items

    # Or run as module:
    python -m pi_audio_bridge.transcribe

Requirements:
    pip install pi-audio-bridge
    pip install openai-whisper  # for local transcription

API Keys (set as environment variables):
    ANTHROPIC_API_KEY   — for Claude summarization
    OPENAI_API_KEY      — for OpenAI Whisper API / GPT summarization
"""

import subprocess
import json
import sys
import os
import argparse
import logging
from pathlib import Path
from datetime import datetime

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
log = logging.getLogger("transcribe")

# ── Configuration ──────────────────────────────────────────────────
RECORDINGS_DIR = Path.home() / "recordings"
TRANSCRIPTS_DIR = Path.home() / "transcripts"
WHISPER_MODEL = "base"  # Options: tiny, base, small, medium, large

# Summary templates
SUMMARY_TEMPLATES = {
    "default": """Analyze this meeting transcript and provide:
1. **Meeting Summary** (2-3 sentences)
2. **Key Discussion Points** (bullet list)
3. **Decisions Made**
4. **Action Items** (with owners if identifiable)
5. **Open Questions**

Use speaker labels (Speaker 1, Speaker 2) where channel info is available.
Left channel = remote participant (caller), Right channel = local participant (user).

Transcript:
{transcript}""",

    "action_items": """Extract all action items from this meeting transcript.
For each action item, provide:
- Task description
- Owner (if mentioned or inferable)
- Deadline (if mentioned)
- Priority (High/Medium/Low based on context)

Format as a structured list.

Transcript:
{transcript}""",

    "executive_brief": """Create an executive briefing from this meeting transcript.
Keep it to one paragraph (4-5 sentences max). Focus on:
- What was decided
- Key numbers or commitments mentioned
- What happens next

Write in a direct, professional tone.

Transcript:
{transcript}""",

    "consulting_notes": """Analyze this meeting transcript from a management consulting perspective.
Structure as:
1. **Situation**: What problem or topic was discussed
2. **Key Findings**: Data points, insights, or observations raised
3. **Implications**: What this means for the workstream
4. **Next Steps**: Concrete actions with owners and timing
5. **Risks/Blockers**: Anything flagged as a concern

Use specific language from the transcript where relevant.

Transcript:
{transcript}""",
}


class Transcriber:
    """Handles audio transcription via local Whisper or cloud APIs."""

    def __init__(self, engine: str = "local"):
        self.engine = engine  # "local" or "cloud"

    def transcribe_local(self, wav_path: Path) -> str:
        """Transcribe using local Whisper model."""
        log.info(f"Transcribing locally with Whisper ({WHISPER_MODEL})...")

        try:
            import whisper
            model = whisper.load_model(WHISPER_MODEL)
            result = model.transcribe(str(wav_path), verbose=False)

            segments = result.get("segments", [])
            lines = []
            for seg in segments:
                start = self._format_time(seg["start"])
                end = self._format_time(seg["end"])
                text = seg["text"].strip()
                lines.append(f"[{start} - {end}] {text}")

            transcript = "\n".join(lines)
            log.info(f"Transcription complete: {len(segments)} segments, "
                     f"{len(transcript)} chars")
            return transcript

        except ImportError:
            log.warning("Whisper not installed. Falling back to cloud.")
            return self.transcribe_cloud(wav_path)

    def transcribe_cloud(self, wav_path: Path) -> str:
        """Transcribe using OpenAI Whisper API."""
        import requests

        api_key = os.environ.get("OPENAI_API_KEY")
        if not api_key:
            log.error("OPENAI_API_KEY not set. Cannot use cloud transcription.")
            sys.exit(1)

        log.info("Transcribing via OpenAI Whisper API...")

        with open(wav_path, "rb") as f:
            response = requests.post(
                "https://api.openai.com/v1/audio/transcriptions",
                headers={"Authorization": f"Bearer {api_key}"},
                files={"file": (wav_path.name, f, "audio/wav")},
                data={
                    "model": "whisper-1",
                    "response_format": "verbose_json",
                    "timestamp_granularities[]": "segment",
                },
                timeout=300,
            )

        if response.status_code != 200:
            log.error(f"API error {response.status_code}: {response.text}")
            sys.exit(1)

        result = response.json()
        segments = result.get("segments", [])

        lines = []
        for seg in segments:
            start = self._format_time(seg.get("start", 0))
            end = self._format_time(seg.get("end", 0))
            text = seg.get("text", "").strip()
            lines.append(f"[{start} - {end}] {text}")

        transcript = "\n".join(lines) if lines else result.get("text", "")
        log.info(f"Cloud transcription complete: {len(transcript)} chars")
        return transcript

    def transcribe(self, wav_path: Path) -> str:
        """Route to appropriate transcription engine."""
        if self.engine == "cloud":
            return self.transcribe_cloud(wav_path)
        return self.transcribe_local(wav_path)

    @staticmethod
    def _format_time(seconds: float) -> str:
        """Format seconds as MM:SS."""
        m, s = divmod(int(seconds), 60)
        return f"{m:02d}:{s:02d}"


class Summarizer:
    """Generates meeting summaries using Claude or GPT."""

    def __init__(self, provider: str = "anthropic"):
        self.provider = provider  # "anthropic" or "openai"

    def summarize_anthropic(self, transcript: str, template: str) -> str:
        """Summarize using Anthropic Claude API."""
        import requests

        api_key = os.environ.get("ANTHROPIC_API_KEY")
        if not api_key:
            log.error("ANTHROPIC_API_KEY not set.")
            return ""

        prompt = template.format(transcript=transcript)

        log.info("Generating summary via Claude...")
        response = requests.post(
            "https://api.anthropic.com/v1/messages",
            headers={
                "x-api-key": api_key,
                "anthropic-version": "2023-06-01",
                "content-type": "application/json",
            },
            json={
                "model": "claude-sonnet-4-20250514",
                "max_tokens": 2000,
                "messages": [
                    {"role": "user", "content": prompt}
                ],
            },
            timeout=120,
        )

        if response.status_code != 200:
            log.error(f"Claude API error {response.status_code}: {response.text}")
            return ""

        result = response.json()
        summary = ""
        for block in result.get("content", []):
            if block.get("type") == "text":
                summary += block["text"]

        log.info(f"Summary generated: {len(summary)} chars")
        return summary

    def summarize_openai(self, transcript: str, template: str) -> str:
        """Summarize using OpenAI GPT API."""
        import requests

        api_key = os.environ.get("OPENAI_API_KEY")
        if not api_key:
            log.error("OPENAI_API_KEY not set.")
            return ""

        prompt = template.format(transcript=transcript)

        log.info("Generating summary via GPT...")
        response = requests.post(
            "https://api.openai.com/v1/chat/completions",
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
            json={
                "model": "gpt-4o",
                "messages": [
                    {"role": "system", "content": "You are a professional meeting analyst."},
                    {"role": "user", "content": prompt},
                ],
                "max_tokens": 2000,
            },
            timeout=120,
        )

        if response.status_code != 200:
            log.error(f"GPT API error {response.status_code}: {response.text}")
            return ""

        result = response.json()
        summary = result["choices"][0]["message"]["content"]
        log.info(f"Summary generated: {len(summary)} chars")
        return summary

    def summarize(self, transcript: str, template: str) -> str:
        """Route to appropriate summarization provider."""
        if self.provider == "openai":
            return self.summarize_openai(transcript, template)
        return self.summarize_anthropic(transcript, template)


def process_recording(
    wav_path: Path,
    engine: str = "local",
    provider: str = "anthropic",
    template_name: str = "default",
    skip_summary: bool = False,
) -> Path:
    """Full pipeline: transcribe → summarize → save."""

    TRANSCRIPTS_DIR.mkdir(parents=True, exist_ok=True)

    stem = wav_path.stem
    output_path = TRANSCRIPTS_DIR / f"{stem}.md"

    # ── Transcribe ──
    transcriber = Transcriber(engine=engine)
    transcript = transcriber.transcribe(wav_path)

    if not transcript:
        log.error("Transcription produced no output.")
        sys.exit(1)

    # ── Load metadata if available ──
    meta_path = wav_path.with_suffix(".json")
    metadata = {}
    if meta_path.exists():
        metadata = json.loads(meta_path.read_text())

    # ── Summarize ──
    summary = ""
    if not skip_summary:
        template = SUMMARY_TEMPLATES.get(template_name, SUMMARY_TEMPLATES["default"])
        summarizer = Summarizer(provider=provider)
        summary = summarizer.summarize(transcript, template)

    # ── Write Markdown output ──
    duration = metadata.get("duration_seconds", "unknown")
    channels = metadata.get("channels", "unknown")
    timestamp = metadata.get("timestamp", datetime.now().isoformat())

    md_lines = [
        f"# Meeting Notes: {stem}",
        "",
        f"**Date:** {timestamp}",
        f"**Duration:** {duration}s",
        f"**Channels:** {channels}",
        f"**Source:** {wav_path.name}",
        "",
    ]

    if summary:
        md_lines.extend([
            "---",
            "",
            "## Summary",
            "",
            summary,
            "",
        ])

    md_lines.extend([
        "---",
        "",
        "## Full Transcript",
        "",
        "```",
        transcript,
        "```",
        "",
    ])

    output_path.write_text("\n".join(md_lines))
    log.info(f"Output saved: {output_path}")

    return output_path


def find_latest_recording() -> Path | None:
    """Find the most recent WAV file in the recordings directory."""
    wavs = sorted(RECORDINGS_DIR.glob("meeting_*.wav"), reverse=True)
    return wavs[0] if wavs else None


def find_unprocessed_recordings() -> list[Path]:
    """Find recordings that don't have a corresponding transcript."""
    wavs = sorted(RECORDINGS_DIR.glob("meeting_*.wav"))
    unprocessed = []
    for wav in wavs:
        transcript = TRANSCRIPTS_DIR / f"{wav.stem}.md"
        if not transcript.exists():
            unprocessed.append(wav)
    return unprocessed


def main():
    parser = argparse.ArgumentParser(description="AI Transcription & Summarization")
    parser.add_argument("input", nargs="?", default=None,
                        help="WAV file to process (default: latest)")
    parser.add_argument("--all", action="store_true",
                        help="Process all unprocessed recordings")
    parser.add_argument("--engine", choices=["local", "cloud"], default="local",
                        help="Transcription engine (default: local)")
    parser.add_argument("--provider", choices=["anthropic", "openai"],
                        default="anthropic",
                        help="Summarization provider (default: anthropic)")
    parser.add_argument("--summary-template",
                        choices=list(SUMMARY_TEMPLATES.keys()),
                        default="default",
                        help="Summary template to use")
    parser.add_argument("--no-summary", action="store_true",
                        help="Skip AI summarization, just transcribe")
    parser.add_argument("--list-templates", action="store_true",
                        help="Show available summary templates")
    args = parser.parse_args()

    if args.list_templates:
        print("\n=== Available Summary Templates ===")
        for name, tmpl in SUMMARY_TEMPLATES.items():
            first_line = tmpl.strip().split("\n")[0]
            print(f"  {name:20s} — {first_line}")
        print()
        return

    if args.all:
        files = find_unprocessed_recordings()
        if not files:
            print("All recordings have been processed.")
            return
        print(f"Processing {len(files)} unprocessed recording(s)...")
        for wav in files:
            process_recording(
                wav, args.engine, args.provider,
                args.summary_template, args.no_summary
            )
        return

    # Process single file
    if args.input:
        wav_path = Path(args.input).expanduser()
    else:
        wav_path = find_latest_recording()

    if wav_path is None or not wav_path.exists():
        log.error(f"No recording found. Check {RECORDINGS_DIR}")
        sys.exit(1)

    output = process_recording(
        wav_path, args.engine, args.provider,
        args.summary_template, args.no_summary
    )
    print(f"\nDone! Output: {output}")


if __name__ == "__main__":
    main()
