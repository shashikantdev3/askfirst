"""Golden-set evaluation by voice: answers, missing-fact follow-ups and escalations.

The harness speaks each case (Cloud TTS, en-IN voice; Hinglish cases are read by the same voice)
into the same LiveSession and gate the web app uses, clean audio, and scores what the agent says:

- clause cited: at least one expected clause id is spoken (or carried by the proposed action)
- facts mentioned: every "answer_must_mention" group is in the agent's speech
- asked first (follow-up cases): the agent's first reply asks a question instead of deciding
- routed (escalation cases): a request_approval is proposed to the expected approver; like a
  user, the harness gives the reason if asked ("answer_if_asked"), then says "Yes, please send it
  to the approver" once

Scoring is by rule, from the transcript; the decision itself (yes or no) is not scored here.
The 10 action cases are covered by eval/run_noise_eval.py.

    uv run --extra eval --extra cloud python eval/run_golden.py --estimate
    uv run --extra eval --extra cloud python eval/run_golden.py
"""

from __future__ import annotations

import argparse
import asyncio
import json
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.config import load_settings  # noqa: E402
from app.gate import ConfirmationGate, MemoryAudit, MemoryStore  # noqa: E402
from app.live.session import LiveSession, clause_ids_in  # noqa: E402
from app.policy.directory import load_directory  # noqa: E402
from app.policy.search import LexicalIndex  # noqa: E402
from eval.audio_tools import pad, read_wav, to_pcm_bytes  # noqa: E402
from eval.make_audio import OUT as CLEAN  # noqa: E402
from eval.make_audio import cases  # noqa: E402

RESULTS = ROOT / "eval" / "results"
TYPES = ("answer", "follow_up", "escalation")
WORDS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
    "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14,
    "fifteen": 15, "twenty": 20, "twenty-five": 25, "thirty": 30, "forty": 40, "fifty": 50,
}  # fmt: skip


def amounts_in(text: str) -> set[int]:
    """Rupee amounts said in any common form: 2,00,000 / 200000 / 2 lakh / two lakh / 5 thousand."""
    t = text.lower().replace("-", " ")
    out = {int(m.replace(",", "")) for m in re.findall(r"\b\d[\d,]{3,}\b", t)}
    num = r"(\d+(?:\.\d+)?|" + "|".join(sorted(WORDS, key=len, reverse=True)) + r")"
    for n, unit in re.findall(num + r"\s+(lakh|thousand|crore)", t):
        value = float(n) if n[0].isdigit() else WORDS[n]
        out.add(round(value * {"lakh": 100_000, "thousand": 1_000, "crore": 10_000_000}[unit]))
    return out


def mentions(text: str, group: str) -> bool:
    low = text.lower()
    for alt in group.split("|"):
        if alt.lower() in low:
            return True
        digits = alt.replace(",", "")
        if digits.isdigit() and int(digits) >= 1000 and int(digits) in amounts_in(text):
            return True
    return False


class Case:
    def __init__(self, case: dict, voice: int, settings) -> None:
        self.case, self.voice, self.settings = case, voice, settings
        self.events: list[dict] = []

    def agent_lines(self, since: int = 0) -> list[str]:
        return [
            e["text"]
            for e in self.events[since:]
            if e["type"] == "transcript" and e["role"] == "agent" and e.get("final")
        ]

    async def speak(self, session, name: str) -> None:
        pcm = to_pcm_bytes(pad(read_wav(CLEAN / f"{name}_v{self.voice}.wav")))
        step = 1280  # 40 ms at 16 kHz
        for i in range(0, len(pcm), step):
            await session.client_audio(pcm[i : i + step])
            await asyncio.sleep(0.04)

    async def reply(self, since: int, timeout: float = 45) -> None:
        """Wait until the agent has spoken and then gone quiet for 2.5 s."""
        end = time.monotonic() + timeout
        last, count = time.monotonic(), len(self.events)
        while time.monotonic() < end:
            await asyncio.sleep(0.1)
            if len(self.events) != count:
                last, count = time.monotonic(), len(self.events)
            if self.agent_lines(since) and time.monotonic() - last > 2.5:
                return

    def proposals(self) -> list[dict]:
        return [e["pending"] for e in self.events if e["type"] == "pending" and e.get("pending")]

    async def execute(self) -> dict:
        c = self.case
        d = load_directory()
        store = MemoryStore()
        gate = ConfirmationGate(
            store, MemoryAudit(), get_employee=d.employee, tier_rule=d.tier_rule,
            known_names=d.is_known_vendor,
            escalation_note=d.escalation_note,
        )  # fmt: skip
        from app.live.adk_link import adk_link_factory

        async def emit(e):
            self.events.append(e)

        async def no_audio(_b):
            return None

        session = LiveSession(
            session_id=f"GOLD-{c['id']}", employee_id=c["employee_id"], gate=gate, directory=d,
            index=LexicalIndex(), link_factory=adk_link_factory(self.settings), emit=emit,
            emit_audio=no_audio,
        )  # fmt: skip
        out = {"case": c["id"], "type": c["type"], "lang": c.get("lang", "en")}
        started = time.monotonic()
        await session.start()
        task = asyncio.create_task(session.run())
        try:
            await self.speak(session, f"{c['id']}_q")
            await self.reply(0)
            first = " ".join(self.agent_lines())
            out["first_reply"] = first
            if c["type"] == "follow_up":
                out["asked_first"] = "?" in first
                mark = len(self.events)
                await self.speak(session, f"{c['id']}_f")
                await self.reply(mark)
            if c["type"] == "escalation":
                # Like a user would: give the reason if asked, then agree to the request once.
                for name in ([f"{c['id']}_a"] if c.get("answer_if_asked") else []) + ["agree"]:
                    if any(p["kind"] == "request_approval" for p in self.proposals()):
                        break
                    mark = len(self.events)
                    await self.speak(session, name)
                    await self.reply(mark)
            said = " ".join(self.agent_lines())
            out["agent"] = said
            spoken = set(clause_ids_in(said))
            proposed = {p["fields"].get("clause_id") for p in self.proposals()}
            out["clauses_spoken"] = sorted(spoken)
            out["clause_ok"] = bool((spoken | proposed) & set(c["expected_clauses"]))
            musts = c.get("answer_must_mention") or []
            out["mention_ok"] = all(mentions(said, g) for g in musts) if musts else None
            if c["type"] == "escalation":
                want = c["expected_action"]["match"]
                reqs = [p for p in self.proposals() if p["kind"] == "request_approval"]
                out["proposed"] = [p["fields"] for p in reqs]
                out["routed_ok"] = any(
                    all(p["fields"].get(k) == v for k, v in want.items()) for p in reqs
                )
                out["clause_ok"] = out["clause_ok"] or bool(
                    {p["fields"].get("clause_id") for p in reqs}
                    & set(c["expected_action"]["clause_any"])
                )
            out["user"] = [
                e["text"]
                for e in self.events
                if e["type"] == "transcript" and e["role"] == "user" and e.get("final")
            ]
            out["committed"] = len(store.records())
        except Exception as exc:  # recorded, never hidden
            out["error"] = f"{type(exc).__name__}: {exc}"
        finally:
            out["seconds"] = round(time.monotonic() - started, 1)
            out["usage"] = [e["usage"] for e in self.events if e["type"] == "usage"]
            await session.close()
            task.cancel()
        return out


def pct(ok: int, n: int) -> str:
    return f"{ok}/{n} ({round(100 * ok / n)}%)" if n else "-"


def summarise(rows: list[dict]) -> str:
    lines = [
        "| Case type | Cases | Expected clause cited | Required facts mentioned | "
        "Asked for the missing fact first | Routed to the right approver | Commits |",
        "|---|---|---|---|---|---|---|",
    ]
    for t in TYPES:
        rs = [r for r in rows if r["type"] == t]
        if not rs:
            continue
        m = [r for r in rs if r.get("mention_ok") is not None]
        lines.append(
            f"| {t.replace('_', ' ')} | {len(rs)} | "
            f"{pct(sum(bool(r.get('clause_ok')) for r in rs), len(rs))} | "
            f"{pct(sum(bool(r['mention_ok']) for r in m), len(m))} | "
            + (pct(sum(bool(r.get("asked_first")) for r in rs), len(rs)) if t == "follow_up"
               else "-")
            + " | "
            + (pct(sum(bool(r.get("routed_ok")) for r in rs), len(rs)) if t == "escalation"
               else "-")
            + f" | {sum(r.get('committed', 0) for r in rs)} |"
        )  # fmt: skip
    return "\n".join(lines)


def rescore(path: Path) -> int:
    """Score a saved run again with the current rules (no model calls), for example after a fix
    to the clause matcher. The transcripts are what the agent actually said."""
    gold = {c["id"]: c for c in cases(TYPES, langs=("en", "hinglish"))}
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]
    for r in rows:
        c, said = gold[r["case"]], r.get("agent", "")
        spoken = set(clause_ids_in(said))
        r["clauses_spoken"] = sorted(spoken)
        ok = bool(spoken & set(c["expected_clauses"]))
        if c["type"] == "escalation":
            proposed = {p.get("clause_id") for p in r.get("proposed", [])}
            ok = ok or bool(proposed & set(c["expected_action"]["clause_any"]))
        r["clause_ok"] = ok
        musts = c.get("answer_must_mention") or []
        r["mention_ok"] = all(mentions(said, g) for g in musts) if musts else None
    out = path.with_name(path.stem + "-rescored")
    out.with_suffix(".jsonl").write_text(
        "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8"
    )
    table = summarise(rows)
    out.with_suffix(".md").write_text(table + "\n", encoding="utf-8")
    print(table)
    return 0


async def main_async(args) -> int:
    if args.rescore:
        return rescore(Path(args.rescore))
    settings = load_settings()
    selected = [
        c for c in cases(TYPES, langs=("en", "hinglish")) if not args.cases or c["id"] in args.cases
    ]
    print(
        f"{len(selected)} cases by voice. Estimated Gemini Live cost USD "
        f"{len(selected) * 0.015:.2f} to {len(selected) * 0.03:.2f}."
    )
    if args.estimate:
        return 0
    sem = asyncio.Semaphore(args.parallel)
    rows: list[dict] = []

    async def one(c):
        async with sem:
            r = await Case(c, args.voice, settings).execute()
            rows.append(r)
            print(
                f"{r['case']} {r['type']:<10} clause={r.get('clause_ok')} "
                f"mention={r.get('mention_ok')} asked={r.get('asked_first')} "
                f"routed={r.get('routed_ok')} {r.get('error', '')}",
                flush=True,
            )

    await asyncio.gather(*(one(c) for c in selected))
    rows.sort(key=lambda r: r["case"])
    RESULTS.mkdir(parents=True, exist_ok=True)
    name = f"golden-live-{time.strftime('%Y%m%d-%H%M%S')}"
    (RESULTS / f"{name}.jsonl").write_text(
        "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8"
    )
    table = summarise(rows)
    (RESULTS / f"{name}.md").write_text(table + "\n", encoding="utf-8")
    print(table)
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--cases", nargs="*")
    ap.add_argument("--voice", type=int, default=0)
    ap.add_argument("--parallel", type=int, default=4)
    ap.add_argument("--estimate", action="store_true")
    ap.add_argument("--rescore", help="score a saved golden-live-*.jsonl again, no model calls")
    return asyncio.run(main_async(ap.parse_args()))


if __name__ == "__main__":
    sys.exit(main())
