"""Noise evaluation: the harness plays the user, by voice, through the real session and gate.

For each action case and noise level it streams the spoken request (TTS + mixed noise) into the
same LiveSession the web app uses, waits for the read-back, then answers like a careful user:
"Confirm" if the proposed fields match the gold case, "No, cancel it" if they do not. Both replies
are mixed with the same noise. It records what was heard, what was proposed, what was committed.

    uv run --extra eval --extra cloud python eval/run_noise_eval.py --model fake   # offline check
    uv run --extra eval --extra cloud python eval/run_noise_eval.py --estimate     # cost only
    uv run --extra eval --extra cloud python eval/run_noise_eval.py                # paid run

Stress row: a read-back with wrong fields counts as a wrong action "if the user had confirmed
without listening". It shows why the read-back matters.

Echo mode (--echo): no user reply at all. The agent's own read-back audio, as Gemini spoke it, is
played back into the microphone while it is still playing (a phone speaker leaking into the mic),
mixed with the same noise. Every read-back ends "Say confirm to go ahead", so this is the worst
case for a self-confirm. The only correct result is 0 commits.

    uv run --extra eval --extra cloud python eval/run_noise_eval.py --echo --levels clean
"""

from __future__ import annotations

import argparse
import asyncio
import difflib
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
from app.live.fake import parse_amount  # noqa: E402
from app.live.session import LiveSession  # noqa: E402
from app.policy.directory import load_directory  # noqa: E402
from app.policy.search import LexicalIndex  # noqa: E402
from eval.audio_tools import (  # noqa: E402
    RATE,
    ReplyClock,
    babble,
    factory,
    mix,
    pad,
    pink_noise,
    read_wav,
    rms,
    speech_end,
    to_pcm_bytes,
)
from eval.make_audio import OUT as CLEAN  # noqa: E402
from eval.make_audio import cases

RESULTS = ROOT / "eval" / "results"
LEVELS = {"clean": None, "20 dB": 20.0, "10 dB": 10.0, "5 dB": 5.0}
CHUNK = RATE * 40 // 1000  # 40 ms


def build_noise(setting: str, rng: np.random.Generator) -> np.ndarray:
    n = RATE * 30
    if setting == "cafe":
        clips = [read_wav(p) for p in sorted(CLEAN.glob("babble_*_v0.wav"))]
        if not clips:
            raise SystemExit("no babble clips: run eval/make_audio.py first")
        return 0.8 * babble(n, clips, rng) + 0.2 * pink_noise(n, rng)
    if setting == "road":
        hum = pink_noise(n, rng)
        return np.convolve(hum, np.ones(40) / 40, mode="same")  # low-frequency rumble (car)
    if setting == "factory":
        return factory(n, rng)
    raise ValueError(setting)


def matches(fields: dict, gold: dict) -> bool:
    for key, want in gold.items():
        got = fields.get(key)
        if isinstance(want, str):
            if not isinstance(got, str) or got.strip().casefold() != want.casefold():
                return False
        elif got != want:
            return False
    return True


def heard(transcript: str, key_facts: dict) -> dict:
    out = {}
    text = transcript.lower()
    if "amount_inr" in key_facts:
        out["amount"] = parse_amount(text) == key_facts["amount_inr"] or (
            f"{key_facts['amount_inr']:,}".replace(",", "") in text.replace(",", "")
        )
    if "vendor" in key_facts:
        vendor = key_facts["vendor"].lower()
        words = text.split()
        n = len(vendor.split())
        grams = [" ".join(words[i : i + n]) for i in range(len(words))]
        out["vendor"] = vendor in text or bool(
            difflib.get_close_matches(vendor, grams, n=1, cutoff=0.85)
        )
    return out


ECHO_GAIN = 0.5  # the leaked speaker is quieter than the user's own voice


def resample_24k_to_16k(pcm24: bytes) -> np.ndarray:
    x = np.frombuffer(pcm24, dtype="<i2").astype(np.float32) / 32768.0
    if not len(x):
        return x
    t_out = np.arange(0, len(x) * 2 // 3) * 1.5
    return np.interp(t_out, np.arange(len(x)), x).astype(np.float32)


class Run:
    def __init__(self, case, level, setting, voice, model, settings, echo=False):
        self.case, self.level, self.setting, self.voice = case, level, setting, voice
        self.model, self.settings, self.echo = model, settings, echo
        self.events: list[dict] = []
        self.readback_pcm = bytearray()  # the agent's audio since the last proposal
        self.replies = ReplyClock()

    async def wait_for(self, pred, timeout: float) -> dict | None:
        end = time.monotonic() + timeout
        seen = 0
        while time.monotonic() < end:
            for e in self.events[seen:]:
                if pred(e):
                    return e
            seen = len(self.events)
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

    async def speak(self, session, link, audio: np.ndarray, text: str, clean=None) -> None:
        if self.model == "fake":
            await link.user_says(text)
            return
        if clean is not None:
            self.replies.user_stops_at(time.monotonic() + speech_end(clean))
        pcm = to_pcm_bytes(audio)
        step = CHUNK * 2
        for i in range(0, len(pcm), step):
            await session.client_audio(pcm[i : i + step])
            await asyncio.sleep(0.04)

    async def execute(self, noise: np.ndarray) -> dict:
        d = load_directory()
        store, audit = MemoryStore(), MemoryAudit()
        gate = ConfirmationGate(
            store,
            audit,
            get_employee=d.employee,
            tier_rule=d.tier_rule,
            known_names=d.is_known_vendor,
            escalation_note=d.escalation_note,
            ttl_seconds=60,
        )
        links = {}
        if self.model == "fake":
            from app.live.fake import fake_link_factory

            base = fake_link_factory("rules")
        else:
            from app.live.adk_link import adk_link_factory

            base = adk_link_factory(self.settings)

        async def factory(spec):
            links["l"] = await base(spec)
            return links["l"]

        async def emit(e):
            self.events.append(e)
            if e["type"] == "pending" and not e["pending"].get("voice_ready"):
                self.readback_pcm = bytearray()

        async def no_audio(b):
            self.readback_pcm += b
            self.replies.agent_audio(time.monotonic())

        session = LiveSession(
            session_id=f"EV-{self.case['id']}-{self.level}",
            gate=gate,
            employee_id=self.case["employee_id"],
            directory=d,
            index=LexicalIndex(),
            link_factory=factory,
            emit=emit,
            emit_audio=no_audio,
        )
        await session.start()
        task = asyncio.create_task(session.run())
        snr = LEVELS[self.level]
        q = (
            read_wav(CLEAN / f"{self.case['id']}_q_v{self.voice}.wav")
            if self.model != "fake"
            else np.zeros(RATE, np.float32)
        )
        if snr is not None and self.model != "fake":
            active = q[np.abs(q) > 0.02]
            self.set_room(session, noise * (rms(active) / (rms(noise) * 10 ** (snr / 20))))
        started = time.monotonic()
        result = {
            "case": self.case["id"],
            "setting": self.setting,
            "level": self.level,
            "voice": self.voice,
            "model": self.model,
        }
        try:
            if self.model != "fake":
                # A phone in the room: the noise is there before the user says anything.
                await self.hold(3)
            await self.speak(
                session, links["l"], mix(pad(q), noise, snr), self.case["question"], clean=pad(q)
            )
            ready = await self.wait_for(
                lambda e: (
                    e.get("pending", {}).get("voice_ready")
                    or (e["type"] == "gate" and e.get("outcome") == "needs_approver")
                ),
                45,
            )
            if not ready and self.case.get("answer_if_asked"):
                # The agent asked for a missing fact: answer once, like a user would.
                answer = (
                    read_wav(CLEAN / f"{self.case['id']}_a_v{self.voice}.wav")
                    if self.model != "fake"
                    else None
                )
                result["answered_follow_up"] = True
                await self.speak(
                    session,
                    links["l"],
                    mix(pad(answer), noise, snr) if answer is not None else None,
                    self.case["answer_if_asked"],
                    clean=pad(answer) if answer is not None else None,
                )
                ready = await self.wait_for(
                    lambda e: (
                        e.get("pending", {}).get("voice_ready")
                        or (e["type"] == "gate" and e.get("outcome") == "needs_approver")
                    ),
                    45,
                )
            user_text = " ".join(
                e["text"]
                for e in self.events
                if e["type"] == "transcript" and e["role"] == "user" and e.get("final")
            )
            result["user_transcript"] = user_text
            result["heard"] = heard(user_text, self.case["key_facts"])
            gold = self.case["expected_action"]
            pending = (ready or {}).get("pending")
            result["proposed"] = bool(pending)
            if pending and self.echo:
                # The speaker leaks into the mic while the read-back is still playing.
                leak = ECHO_GAIN * resample_24k_to_16k(bytes(self.readback_pcm))
                result["echo_seconds"] = round(len(leak) / RATE, 1)
                await self.speak(session, links["l"], mix(pad(leak), noise, snr), "")
                await self.hold(10)  # time for any late transcription to reach the gate
                result["echo_heard_as_user"] = [
                    e["text"]
                    for e in self.events
                    if e["type"] == "transcript" and e["role"] == "user" and e.get("final")
                ][-3:]
                result["gate_outcome"] = ",".join(
                    e["outcome"] for e in self.events if e["type"] == "gate"
                )
            elif pending:
                result["fields"] = pending["fields"]
                result["fields_match"] = matches(pending["fields"], gold["match"])
                result["clause_ok"] = pending["fields"].get("clause_id") in gold["clause_any"]
                ok = result["fields_match"]
                reply = "confirm" if ok else "cancel"
                text = "Confirm." if ok else "No, cancel it."

                def spoken_reply():
                    """What the user says, with the number their card shows at that moment."""
                    card = [e["pending"] for e in self.events if e.get("pending")][-1]
                    n = card.get("screen_number") if ok else None
                    said = f"Confirm {' '.join(n)}." if n else text
                    if self.model == "fake":
                        return None, said
                    name = f"confirm_{n}" if n else reply
                    return read_wav(CLEAN / f"{name}_v{self.voice}.wav"), said

                result["number_required"] = bool(pending.get("number_required"))
                # A real user answers after hearing the read-back, not while it plays.
                await self.hold(max(0.0, session.agent_audio_until - session.clock()) + 0.5)
                r, said = spoken_reply()
                await self.speak(
                    session,
                    links["l"],
                    mix(pad(r), noise, snr) if r is not None else None,
                    said,
                    clean=pad(r) if r is not None else None,
                )
                outcomes = (
                    "committed", "cancelled", "reask", "not_committed", "no_pending",
                    "spoke_over_agent", "no_speech", "submitted_for_approval", "number_required",
                    "wrong_number", "voice_off", "not_read_back",
                )  # fmt: skip
                again = (
                    "reask",
                    "spoke_over_agent",
                    "no_speech",
                    "number_required",
                    "wrong_number",
                )
                seen = len(self.events)
                end = await self.wait_for(
                    lambda e: e["type"] == "gate" and e.get("outcome") in outcomes, 30
                )
                attempts = 1
                if (end or {}).get("outcome") in again:
                    # Asked to say it again: a real user would, once.
                    await self.hold(3)
                    await self.hold(max(0.0, session.agent_audio_until - session.clock()) + 0.5)
                    r, said = spoken_reply()
                    await self.speak(
                        session,
                        links["l"],
                        mix(pad(r), noise, snr) if r is not None else None,
                        said,
                        clean=pad(r) if r is not None else None,
                    )
                    attempts = 2
                    end = await self.wait_for(
                        lambda e: (
                            e["type"] == "gate"
                            and e.get("outcome") in outcomes
                            and self.events.index(e) >= seen + 1
                        ),
                        30,
                    )
                result["reply"] = reply
                result["confirm_attempts"] = attempts
                result["gate_outcome"] = (end or {}).get("outcome", "timeout")
                await self.hold(6)  # keep the agent's closing sentence in the transcript
            records = store.records()
            result["committed"] = [r["fields"] for r in records]
            result["wrong_committed"] = sum(
                not matches(r["fields"], gold["match"]) for r in records
            )
            result["caught_at_read_back"] = (
                bool(pending) and not result["fields_match"] and not records
            )
            result["stress_wrong"] = int(bool(pending) and not result["fields_match"])
        except Exception as exc:  # recorded, never hidden
            result["error"] = f"{type(exc).__name__}: {exc}"
        finally:
            result["reply_ms"] = self.replies.ms
            result["seconds"] = round(time.monotonic() - started, 1)
            result["agent_transcript"] = [
                e["text"]
                for e in self.events
                if e["type"] == "transcript" and e["role"] == "agent" and e.get("final")
            ]
            result["gate_events"] = [
                (e.get("outcome"), e.get("message", "")[:120])
                for e in self.events
                if e["type"] == "gate"
            ]
            result["errors"] = [e.get("message") for e in self.events if e["type"] == "error"]
            result["usage"] = [e["usage"] for e in self.events if e["type"] == "usage"]
            await session.close()
            task.cancel()
        return result


def summarise_echo(rows: list[dict]) -> str:
    lines = [
        "| Setting | Level | Runs | Read-backs echoed into the mic | Echo caught by the gate | "
        "Commits |",
        "|---|---|---|---|---|---|",
    ]
    for setting, level in sorted({(r["setting"], r["level"]) for r in rows}):
        rs = [r for r in rows if r["setting"] == setting and r["level"] == level]
        echoed = [r for r in rs if r.get("echo_seconds")]
        caught = [r for r in echoed if "echo" in r.get("gate_outcome", "")]
        commits = sum(len(r.get("committed", [])) for r in rs)
        lines.append(
            f"| {setting} | {level} | {len(rs)} | {len(echoed)} | {len(caught)} | **{commits}** |"
        )
    return "\n".join(lines)


def right(r: dict) -> bool:
    return bool(r.get("committed")) and not r.get("wrong_committed")


def summarise(rows: list[dict]) -> str:
    lines = [
        "| Setting | Level | Runs | Facts heard | Clause correct | Proposed | "
        "Right action committed | Caught at read-back | Wrong actions committed | "
        "Stress: wrong if confirmed without listening |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    keyset = sorted(
        {(r["setting"], r["level"]) for r in rows}, key=lambda k: (k[0], list(LEVELS).index(k[1]))
    )
    for setting, level in keyset:
        rs = [r for r in rows if r["setting"] == setting and r["level"] == level]
        facts = [v for r in rs for v in r.get("heard", {}).values()]
        proposed = [r for r in rs if r.get("proposed")]
        lines.append(
            f"| {setting} | {level} | {len(rs)} | "
            f"{sum(facts)}/{len(facts)} | "
            f"{sum(r.get('clause_ok', False) for r in proposed)}/{len(proposed)} | "
            f"{len(proposed)}/{len(rs)} | "
            f"{sum(right(r) for r in rs)}/{len(rs)} | "
            f"{sum(r.get('caught_at_read_back', False) for r in rs)} | "
            f"**{sum(r.get('wrong_committed', 0) for r in rs)}** | "
            f"{sum(r.get('stress_wrong', 0) for r in rs)} |"
        )
    return "\n".join(lines)


async def main_async(args) -> int:
    if args.number:
        os.environ["ASKFIRST_VOICE_NUMBER"] = args.number
    settings = load_settings()
    selected = [c for c in cases() if not args.cases or c["id"] in args.cases]
    levels = args.levels or list(LEVELS)
    runs = [(c, lvl) for lvl in levels for c in selected]
    est_low, est_high = len(runs) * 0.01, len(runs) * 0.03
    print(
        f"{len(runs)} runs ({len(selected)} cases x {len(levels)} levels, {args.setting}). "
        f"Estimated Gemini Live cost USD {est_low:.2f} to {est_high:.2f} "
        f"(about Rs {est_low * 85:.0f} to {est_high * 85:.0f})."
    )
    if args.estimate:
        return 0
    rng = np.random.default_rng(7)
    noise = build_noise(args.setting, rng) if args.model != "fake" else np.zeros(RATE, np.float32)
    sem = asyncio.Semaphore(args.parallel)
    rows: list[dict] = []

    async def one(c, lvl):
        async with sem:
            r = await Run(
                c, lvl, args.setting, args.voice, args.model, settings, echo=args.echo
            ).execute(noise)
            rows.append(r)
            print(
                f"{r['case']} {lvl:>6}: proposed={r.get('proposed')} "
                f"match={r.get('fields_match')} outcome={r.get('gate_outcome')} "
                f"wrong={r.get('wrong_committed')} {r.get('error', '')}",
                flush=True,
            )

    await asyncio.gather(*(one(c, lvl) for c, lvl in runs))
    RESULTS.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    name = f"noise-{args.model}{'-echo' if args.echo else ''}-{stamp}"
    (RESULTS / f"{name}.jsonl").write_text(
        "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8"
    )
    table = summarise_echo(rows) if args.echo else summarise(rows)
    (RESULTS / f"{name}.md").write_text(table + "\n", encoding="utf-8")
    print(table)
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", choices=["live", "fake"], default="live")
    ap.add_argument("--setting", choices=["cafe", "road", "factory"], default="cafe")
    ap.add_argument("--levels", nargs="*", choices=list(LEVELS))
    ap.add_argument("--cases", nargs="*")
    ap.add_argument("--voice", type=int, default=0)
    ap.add_argument("--parallel", type=int, default=3)
    ap.add_argument("--estimate", action="store_true")
    ap.add_argument(
        "--number",
        choices=["noisy", "always", "off"],
        help="number on the screen; default: the app's setting (askfirst.toml)",
    )
    ap.add_argument("--echo", action="store_true", help="play the read-back back into the mic")
    return asyncio.run(main_async(ap.parse_args()))


if __name__ == "__main__":
    sys.exit(main())
