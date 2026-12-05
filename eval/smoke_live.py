"""First live call: one typed question to Gemini Live through the real session and tools.

    uv run --extra cloud python eval/smoke_live.py

Cost: one short turn, well under Rs 5. Prints the agent's transcript, clauses, timings, usage.
"""

from __future__ import annotations

import asyncio
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.config import load_settings  # noqa: E402
from app.gate import ConfirmationGate, MemoryAudit, MemoryStore  # noqa: E402
from app.live.adk_link import adk_link_factory  # noqa: E402
from app.live.session import LiveSession  # noqa: E402
from app.policy.directory import load_directory  # noqa: E402
from app.policy.search import LexicalIndex  # noqa: E402

QUESTION = sys.argv[1] if len(sys.argv) > 1 else "What is the hotel limit per night in Chennai?"


async def main() -> int:
    settings = load_settings()
    print(
        f"model={settings.live_model} location={settings.live_location} "
        f"project={settings.project or '(from ADC)'}"
    )
    d = load_directory()
    gate = ConfirmationGate(
        MemoryStore(),
        MemoryAudit(),
        get_employee=d.employee,
        tier_rule=d.tier_rule,
        known_names=d.is_known_vendor,
        escalation_note=d.escalation_note,
    )
    events, audio = [], []
    t0 = time.monotonic()

    async def emit(e):
        e["t"] = round(time.monotonic() - t0, 2)
        events.append(e)

    async def emit_audio(b):
        audio.append(b)

    s = LiveSession(
        session_id="SMOKE",
        employee_id="E101",
        gate=gate,
        directory=d,
        index=LexicalIndex(),
        link_factory=adk_link_factory(settings),
        emit=emit,
        emit_audio=emit_audio,
    )
    await s.start()
    task = asyncio.create_task(s.run())
    t_ready = time.monotonic() - t0
    await s.client_message({"type": "text", "text": QUESTION})
    t_sent = time.monotonic()
    first_audio = None
    for _ in range(900):
        await asyncio.sleep(0.1)
        if audio and first_audio is None:
            first_audio = time.monotonic() - t_sent
        spoke = [
            e
            for e in events
            if e["type"] == "transcript" and e["role"] == "agent" and e.get("final")
        ]
        if spoke and events[-1]["type"] == "turn_complete":
            break
        if any(e["type"] == "error" for e in events):
            break
    print(f"session ready after {t_ready:.1f}s; first audio {first_audio}s after the question")
    await s.close()
    task.cancel()
    for e in events:
        if e["type"] in ("transcript", "clauses", "error", "turn_complete", "usage") and (
            e.get("final", True)
        ):
            print(e["t"], e["type"], {k: v for k, v in e.items() if k not in ("type", "t")})
    print(f"audio bytes received: {sum(map(len, audio))}")
    return 0 if audio else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
