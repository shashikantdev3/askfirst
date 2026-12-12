"""Generate the synthetic user audio for the eval with Cloud Text-to-Speech (ADC, no keys).

    uv run --extra eval python eval/make_audio.py --dry-run   # characters and cost, no call
    uv run --extra eval python eval/make_audio.py             # writes eval/audio/clean/*.wav

Voices: two Indian English voices. About 3,000 characters in total, inside the monthly free tier.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

OUT = ROOT / "eval" / "audio" / "clean"
GOLDEN = ROOT / "eval" / "golden.jsonl"
PHRASES = {
    "confirm": "Confirm.",
    "cancel": "No, cancel it.",
    "agree": "Yes, please send it to the approver.",
}
BABBLE_LINES = [
    "Did you see the match last night, it went to the final over.",
    "I will take the masala chai and one veg sandwich please.",
    "The meeting moved to Thursday afternoon after lunch.",
    "My sister is coming from Bengaluru next week for the wedding.",
    "Can you send me the photos from the trip when you get a chance.",
    "The traffic on the ring road was terrible again this morning.",
]


DIGITS = dict(
    zip("23456789", ("two", "three", "four", "five", "six", "seven", "eight", "nine"), strict=True)
)
ALL_TYPES = ("answer", "follow_up", "action", "escalation")


def cases(types=("action",), langs=("en",)) -> list[dict]:
    rows = [json.loads(line) for line in GOLDEN.read_text(encoding="utf-8").splitlines() if line]
    return [r for r in rows if r["type"] in types and r.get("lang", "en") in langs]


def plan() -> list[tuple[str, str]]:
    every = cases(ALL_TYPES, langs=("en", "hinglish"))  # Hinglish is read by an en-IN voice
    items = [(f"{c['id']}_q", c["question"]) for c in every]
    items += [(f"{c['id']}_a", c["answer_if_asked"]) for c in every if c.get("answer_if_asked")]
    items += [(f"{c['id']}_f", c["follow_up_reply"]) for c in every if c.get("follow_up_reply")]
    items += list(PHRASES.items())
    items += [
        (f"confirm_{a}{b}", f"Confirm, {DIGITS[a]} {DIGITS[b]}.")
        for a in DIGITS
        for b in DIGITS
        if a != b
    ]
    items += [(f"babble_{i}", t) for i, t in enumerate(BABBLE_LINES)]
    return items


def pick_voices(client, wanted: int = 2) -> list[str]:
    voices = [v.name for v in client.list_voices(language_code="en-IN").voices]
    for family in ("Chirp3-HD", "Neural2", "Wavenet", "Standard"):
        chosen = [v for v in voices if family in v]
        if len(chosen) >= wanted:
            return chosen[:wanted]
    return voices[:wanted]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    items = plan()
    chars = sum(len(t) for _, t in items) * 2
    print(f"{len(items)} phrases x 2 voices, {chars} characters (free tier: 1M per month)")
    if args.dry_run:
        return 0
    from google.cloud import texttospeech as tts

    client = tts.TextToSpeechClient()
    voices = pick_voices(client)
    print("voices:", voices)
    for vi, voice in enumerate(voices):
        for name, text in items:
            if name.startswith(("babble", "confirm_")) and vi > 0:
                continue
            target = OUT / f"{name}_v{vi}.wav"
            if target.exists():
                continue
            resp = client.synthesize_speech(
                input=tts.SynthesisInput(text=text),
                voice=tts.VoiceSelectionParams(language_code="en-IN", name=voice),
                audio_config=tts.AudioConfig(
                    audio_encoding=tts.AudioEncoding.LINEAR16, sample_rate_hertz=16000
                ),
            )
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(resp.audio_content)  # LINEAR16 comes as a WAV file
            print("wrote", target.relative_to(ROOT))
    return 0


if __name__ == "__main__":
    sys.exit(main())
