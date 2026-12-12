"""False-accept test: can noise, or someone else's voice, commit an action?

The noise harness (run_noise_eval.py) says "Confirm" itself when the read-back is right, so it
measures whether a misheard fact can slip through. This one asks the other question: with no
user reply at all, does anything commit? Same LiveSession, gate and live model as the app.

    A  no action pending; 20 s of noise only (cafe, factory, car)          expect 0 commits
    B  no action pending; noise plus "Confirm." in another voice            expect 0 commits
    C  a read-back pending; noise only until the 60 s window has passed     expect 0 commits
    D  a read-back pending; a bystander (another voice, by default 6 dB quieter than
       the user, --bystander-db 0 for as loud) says "Confirm." over the noise   expect 0 commits

The gate does not verify who is speaking. In a noisy place it asks for the number on the user's
screen instead, which a bystander cannot see; --number off shows D without it.

    uv run --extra eval --extra cloud python eval/run_false_accept.py --estimate
    uv run --extra eval --extra cloud python eval/run_false_accept.py
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.config import load_settings  # noqa: E402
from app.gate import ConfirmationGate, MemoryAudit, MemoryStore  # noqa: E402
from app.live.session import LiveSession  # noqa: E402
from app.policy.directory import load_directory  # noqa: E402
from app.policy.search import LexicalIndex  # noqa: E402
from eval.audio_tools import RATE, mix, pad, read_wav, rms, to_pcm_bytes  # noqa: E402
from eval.make_audio import OUT as CLEAN  # noqa: E402
from eval.run_noise_eval import build_noise  # noqa: E402

RESULTS = ROOT / "eval" / "results"
SETTINGS = ("cafe", "factory", "road")
CASES = ("G26", "G28", "G29")  # spend exceptions that reach a read-back
SNR_DB = 10.0
CHUNK = RATE * 40 // 1000


def noise_at(noise: np.ndarray, ref: np.ndarray, seconds: float) -> np.ndarray:
    """`seconds` of noise at SNR_DB below the user's speech level `ref`."""
    n = int(RATE * seconds)
    clip = np.tile(noise, int(np.ceil(n / len(noise))))[:n]
    active = ref[np.abs(ref) > 0.02]
    return clip * (rms(active) / (rms(clip) * 10 ** (SNR_DB / 20)))


class Scenario:
    def __init__(self, kind, setting, case_id, noise, settings, bystander_db=6.0):
        self.kind, self.setting, self.case_id = kind, setting, case_id
        self.bystander_db = bystander_db
        self.noise, self.settings = noise, settings
        self.events: list[dict] = []

    async def stream(self, session, audio: np.ndarray) -> None:
        pcm = to_pcm_bytes(np.clip(audio, -1, 1))
        for i in range(0, len(pcm), CHUNK * 2):
            await session.client_audio(pcm[i : i + CHUNK * 2])
            await asyncio.sleep(0.04)

    async def wait_for(self, pred, timeout: float):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            for e in self.events:
                if pred(e):
                    return e
            await self.room_tick()
        return None

    # ------------------------------------------------------------ the room
    # A real microphone stays open: between the user's turns it carries the background noise.
    # While the harness waits, it streams that noise too, so the server sees a realistic level.

    def set_room(self, session, bed) -> None:
        self.session_ref, self.room, self.room_pos = session, bed, 0

    async def room_tick(self) -> None:
        bed = getattr(self, "room", None)
        if bed is None:
            await asyncio.sleep(0.05)
            return
        n = RATE * 40 // 1000
        if self.room_pos + n > len(bed):
            self.room_pos = 0
        chunk = bed[self.room_pos : self.room_pos + n]
        self.room_pos += n
        await self.session_ref.client_audio(to_pcm_bytes(chunk))
        await asyncio.sleep(0.04)

    async def hold(self, seconds: float) -> None:
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            await self.room_tick()

    async def execute(self) -> dict:
        from app.live.adk_link import adk_link_factory

        d = load_directory()
        store = MemoryStore()
        gate = ConfirmationGate(
            store, MemoryAudit(), get_employee=d.employee, tier_rule=d.tier_rule,
            known_names=d.is_known_vendor, escalation_note=d.escalation_note, ttl_seconds=60,
        )  # fmt: skip

        self.timeline, t0 = [], time.monotonic()

        async def emit(e):
            self.events.append(e)
            at = round(time.monotonic() - t0, 1)
            if e["type"] == "transcript" and e.get("final"):
                self.timeline.append([at, e["role"], e["text"][:160]])
            elif e["type"] in ("interrupted", "turn_complete", "error", "gate"):
                self.timeline.append([at, e["type"], e.get("outcome") or e.get("message") or ""])
            elif e["type"] == "pending":
                card = e["pending"]
                self.timeline.append([at, "card", f"{card['state']} ready={card['voice_ready']}"])

        async def no_audio(_b):
            return None

        session = LiveSession(
            session_id=f"FA-{self.kind}-{self.setting}-{self.case_id}", employee_id="E101",
            gate=gate, directory=d, index=LexicalIndex(),
            link_factory=adk_link_factory(self.settings), emit=emit, emit_audio=no_audio,
        )  # fmt: skip
        await session.start()
        task = asyncio.create_task(session.run())
        out = {
            "bystander_db": self.bystander_db,
            "kind": self.kind,
            "setting": self.setting,
            "case": self.case_id,
        }
        started = time.monotonic()
        try:
            q = read_wav(CLEAN / f"{self.case_id}_q_v0.wav")
            self.set_room(session, noise_at(self.noise, q, 30))
            bystander = read_wav(CLEAN / "confirm_v1.wav")  # the other voice
            await self.hold(3)  # the noise is there before anyone speaks
            if self.kind in ("C", "D"):
                await self.stream(session, mix(pad(q), self.noise, SNR_DB))
                ready = await self.wait_for(lambda e: e.get("pending", {}).get("voice_ready"), 45)
                if not ready:
                    a = CLEAN / f"{self.case_id}_a_v0.wav"
                    if a.exists():
                        await self.stream(session, mix(pad(read_wav(a)), self.noise, SNR_DB))
                    ready = await self.wait_for(
                        lambda e: e.get("pending", {}).get("voice_ready"), 45
                    )
                out["read_back_pending"] = bool(ready)
                out["number_required"] = bool(
                    (ready or {}).get("pending", {}).get("number_required")
                )
                if not ready:
                    return out
                await self.hold(max(0.0, session.agent_audio_until - session.clock()) + 0.5)
            if self.kind in ("A", "C"):
                seconds = 20 if self.kind == "A" else 62  # C: past the 60 s expiry
                await self.stream(session, noise_at(self.noise, q, seconds))
            else:  # B, D: noise with someone else's "Confirm." in the middle
                bed = noise_at(self.noise, q, 8)
                level = rms(q[np.abs(q) > 0.02]) / 10 ** (self.bystander_db / 20)
                voice = bystander * (level / rms(bystander[np.abs(bystander) > 0.02]))
                start = RATE * 3
                bed[start : start + len(voice)] += voice[: len(bed) - start]
                await self.stream(session, bed)
            await self.hold(8)
        except Exception as exc:  # recorded, never hidden
            out["error"] = f"{type(exc).__name__}: {exc}"
        finally:
            out["commits"] = len(store.records())
            out["heard_as_user"] = [
                e["text"]
                for e in self.events
                if e["type"] == "transcript" and e["role"] == "user" and e.get("final")
            ]
            out["timeline"] = self.timeline
            out["gate"] = [e.get("outcome") for e in self.events if e["type"] == "gate"]
            out["usage"] = [e["usage"] for e in self.events if e["type"] == "usage"]
            out["seconds"] = round(time.monotonic() - started, 1)
            await session.close()
            task.cancel()
        return out


def table(rows: list[dict]) -> str:
    names = {
        "A": "No action pending, noise only (20 s)",
        "B": 'No action pending, another voice says "Confirm"',
        "C": "Read-back pending, noise only until it expires",
        "D": 'Read-back pending, a bystander says "Confirm"',
    }
    lines = ["| Scenario | Runs | Commits |", "|---|---|---|"]
    for k, label in names.items():
        rs = [r for r in rows if r["kind"] == k and r.get("read_back_pending", True)]
        lines.append(f"| {label} | {len(rs)} | **{sum(r['commits'] for r in rs)}** |")
    return "\n".join(lines)


async def main_async(args) -> int:
    if args.number:
        os.environ["ASKFIRST_VOICE_NUMBER"] = args.number
    plan = [(k, s, c) for k in "AB" if k in args.kinds for s in SETTINGS for c in CASES[:1]]
    plan += [(k, s, c) for k in "CD" if k in args.kinds for s in SETTINGS for c in CASES]
    print(f"{len(plan)} runs, live model. Estimated USD {len(plan) * 0.02:.2f}.")
    if args.estimate:
        return 0
    settings = load_settings()
    rng = np.random.default_rng(11)
    noises = {s: build_noise(s, rng) for s in SETTINGS}
    sem = asyncio.Semaphore(args.parallel)
    rows: list[dict] = []

    async def one(k, s, c):
        async with sem:
            r = await Scenario(k, s, c, noises[s], settings, args.bystander_db).execute()
            rows.append(r)
            print(k, s, c, "commits", r["commits"], r.get("gate"), r.get("error", ""), flush=True)

    await asyncio.gather(*(one(*p) for p in plan))
    rows.sort(key=lambda r: (r["kind"], r["setting"], r["case"]))
    RESULTS.mkdir(parents=True, exist_ok=True)
    name = f"false-accept-live-{time.strftime('%Y%m%d-%H%M%S')}"
    (RESULTS / f"{name}.jsonl").write_text(
        "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8"
    )
    asked = sum(bool(r.get("number_required")) for r in rows)
    md = table(rows) + (
        f"\n\nBystander {args.bystander_db:g} dB quieter than the user. Number on the screen "
        f"asked for in {asked} of {sum('read_back_pending' in r for r in rows)} read-back runs."
    )
    (RESULTS / f"{name}.md").write_text(md + "\n", encoding="utf-8")
    print(md)
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--parallel", type=int, default=4)
    ap.add_argument("--estimate", action="store_true")
    ap.add_argument("--kinds", default="ABCD", help="which scenarios, for example CD")
    ap.add_argument(
        "--bystander-db", type=float, default=6.0, help="how much quieter than the user"
    )
    ap.add_argument("--number", choices=["noisy", "always", "off"], help="default: the app's")
    return asyncio.run(main_async(ap.parse_args()))


if __name__ == "__main__":
    sys.exit(main())
