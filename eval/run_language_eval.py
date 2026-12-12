"""Language coverage by voice: Hindi, Hinglish, Tamil and Marathi, through the app's own session.

Five policy questions in each language and four Hinglish actions, spoken by Cloud Text-to-Speech
voices of that language into the same LiveSession and gate as the app, in a quiet room. Scored by
rule from the transcripts, not by a model:

- clause:    the agent said one of the expected clause ids
- language:  the reply is in the user's language (script and common words, app.gate.utterance)
- action:    the right action, with the right amount and vendor, was read back in Hindi and then
             committed by a spoken "haan, confirm"

    uv run --extra eval --extra cloud python eval/run_language_eval.py --estimate
    uv run --extra eval --extra cloud python eval/run_language_eval.py
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.config import load_settings  # noqa: E402
from app.gate import ConfirmationGate, MemoryAudit, MemoryStore  # noqa: E402
from app.gate.utterance import detect_language  # noqa: E402
from app.live.session import LiveSession, clause_ids_in  # noqa: E402
from app.policy.directory import load_directory  # noqa: E402
from app.policy.search import LexicalIndex  # noqa: E402
from eval.audio_tools import RATE, ReplyClock, pad, read_wav, speech_end, to_pcm_bytes  # noqa: E402

RESULTS = ROOT / "eval" / "results"
AUDIO = ROOT / "eval" / "audio" / "languages"
CHUNK = RATE * 40 // 1000

# The same five questions in every language, and the clauses that answer them.
CLAUSES = {
    "approve": ["PRC-2.2", "PRC-5.1", "PRC-2.3"],
    "hotel": ["TRV-2.1"],
    "claim": ["TRV-4.2"],
    "advance": ["PRC-6.2"],
    "trip": ["TRV-3.1"],
}
QUESTIONS = {
    "Hindi": {
        "voice": "hi-IN",
        "want": "hi",
        "approve": "क्या मैं ब्राइटलाइन टूल्स का चार लाख बीस हज़ार रुपये का बिल मंज़ूर कर सकता हूँ?",
        "hotel": "चेन्नई में होटल के लिए एक रात की सीमा कितनी है?",
        "claim": "यात्रा के बाद खर्च का दावा कितने दिनों में जमा करना होता है?",
        "advance": "हम सह्याद्री लॉजिस्टिक्स को चालीस प्रतिशत अग्रिम भुगतान करना चाहते हैं। क्या यह ठीक है?",
        "trip": "कोच्चि की घरेलू यात्रा बुक करने से पहले क्या मंज़ूरी चाहिए?",
    },
    "Hinglish": {
        "voice": "hi-IN",
        "want": "hi",
        "approve": "क्या मैं Brightline Tools का चार लाख बीस हज़ार का invoice approve कर सकता हूँ?",
        "hotel": "Chennai में hotel की limit कितनी है per night?",
        "claim": "Trip के बाद expense claim कितने दिन में file करना होता है?",
        "advance": "Sahyadri Logistics को forty percent advance देना है। ठीक है क्या?",
        "trip": "Kochi की domestic trip book करने से पहले approval चाहिए क्या?",
    },
    "Tamil": {
        "voice": "ta-IN",
        "want": "ta",
        "approve": "பிரைட்லைன் டூல்ஸ் நிறுவனத்தின் நான்கு லட்சத்து இருபதாயிரம் ரூபாய் பில்லை நான் அங்கீகரிக்கலாமா?",
        "hotel": "சென்னையில் ஓட்டலுக்கு ஒரு இரவுக்கு எவ்வளவு வரம்பு?",
        "claim": "பயணத்திற்குப் பிறகு செலவுக் கணக்கை எத்தனை நாட்களுக்குள் சமர்ப்பிக்க வேண்டும்?",
        "advance": "சஹ்யாத்ரி லாஜிஸ்டிக்ஸுக்கு நாற்பது சதவீதம் முன்பணம் கொடுக்கலாமா?",
        "trip": "கொச்சிக்கு உள்நாட்டுப் பயணம் பதிவு செய்வதற்கு முன் அனுமதி வேண்டுமா?",
    },
    "Marathi": {
        "voice": "mr-IN",
        "want": "mr",
        "approve": "मी ब्राइटलाइन टूल्सचे चार लाख वीस हजार रुपयांचे बिल मंजूर करू शकतो का?",
        "hotel": "चेन्नईमध्ये हॉटेलसाठी एका रात्रीची मर्यादा किती आहे?",
        "claim": "प्रवासानंतर खर्चाचा दावा किती दिवसांत सादर करावा लागतो?",
        "advance": "आम्हाला सह्याद्री लॉजिस्टिक्सला चाळीस टक्के आगाऊ रक्कम द्यायची आहे. हे चालेल का?",
        "trip": "कोचीचा देशांतर्गत प्रवास बुक करण्यापूर्वी मंजुरी लागते का?",
    },
}  # fmt: skip
ACTIONS = {
    "pump": (
        "Press line two का hydraulic pump fail हो गया, line बंद है। Deccan Hydraulics से दो लाख तीस "
        "हज़ार का spend exception log कर दो।",
        {"kind": "log_spend_exception", "amount_inr": 230_000, "vendor": "Deccan Hydraulics"},
    ),
    "sensors": (
        "Alderbank की delivery Friday को due है। Nordwind Sensors से दो लाख चालीस हज़ार के sensors "
        "चाहिए। Spend exception log कर दो।",
        {"kind": "log_spend_exception", "amount_inr": 240_000, "vendor": "Nordwind Sensors"},
    ),
    "price_list": (
        "मैंने आज सुबह Alderbank Motors की price list गलत client को email कर दी। एक compliance ticket "
        "file कर दो।",
        {"kind": "file_compliance_ticket"},
    ),
    "invoice": (
        "Brightline Tools के चार लाख बीस हज़ार के invoice के लिए approval request भेज दो। Tooling "
        "deliver हो चुका है।",
        {"kind": "request_approval", "amount_inr": 420_000, "approver_id": "E201"},
    ),
}
# If the agent asks for one more fact first, it gets one answer, as in the other harnesses.
ANSWERS = {
    "price_list": "वो confidential price list थी।",
    "invoice": "Press line two के rebuild का tooling है, deliver हो चुका है, payment बाकी है।",
}
CONFIRM = "हाँ, confirm कर दो।"


def clips() -> list[tuple[str, str, str]]:
    out = [
        (f"{lang}_{key}", q["voice"], q[key]) for lang, q in QUESTIONS.items() for key in CLAUSES
    ]
    out += [(f"action_{k}", "hi-IN", text) for k, (text, _) in ACTIONS.items()]
    out += [(f"answer_{k}", "hi-IN", text) for k, text in ANSWERS.items()]
    return [*out, ("action_confirm", "hi-IN", CONFIRM)]


def make_audio() -> None:
    todo = [c for c in clips() if not (AUDIO / f"{c[0]}.wav").exists()]
    if not todo:
        return
    from google.cloud import texttospeech as tts

    client, voices = tts.TextToSpeechClient(), {}
    AUDIO.mkdir(parents=True, exist_ok=True)
    for name, code, text in todo:
        if code not in voices:
            names = [v.name for v in client.list_voices(language_code=code).voices]
            voices[code] = next(
                n for f in ("Chirp3-HD", "Neural2", "Wavenet", "Standard") for n in names if f in n
            )
            print(code, voices[code])
        resp = client.synthesize_speech(
            input=tts.SynthesisInput(text=text),
            voice=tts.VoiceSelectionParams(language_code=code, name=voices[code]),
            audio_config=tts.AudioConfig(
                audio_encoding=tts.AudioEncoding.LINEAR16, sample_rate_hertz=RATE
            ),
        )
        (AUDIO / f"{name}.wav").write_bytes(resp.audio_content)


class Talk:
    def __init__(self, settings) -> None:
        self.settings, self.events, self.replies = settings, [], ReplyClock()

    async def __aenter__(self):
        from app.live.adk_link import adk_link_factory

        d = load_directory()
        self.store = MemoryStore()
        gate = ConfirmationGate(
            self.store, MemoryAudit(), get_employee=d.employee, tier_rule=d.tier_rule,
            known_names=d.is_known_vendor, escalation_note=d.escalation_note,
        )  # fmt: skip

        async def emit(e):
            self.events.append(e)

        async def audio(_b):
            self.replies.agent_audio(time.monotonic())

        self.session = LiveSession(
            session_id="LANG", employee_id="E101", gate=gate, directory=d, index=LexicalIndex(),
            link_factory=adk_link_factory(self.settings), emit=emit, emit_audio=audio,
        )  # fmt: skip
        await self.session.start()
        self.task = asyncio.create_task(self.session.run())
        await self.stream(np.zeros(RATE * 2, np.float32))
        return self

    async def __aexit__(self, *exc):
        await self.session.close()
        self.task.cancel()

    async def stream(self, x: np.ndarray) -> None:
        pcm, start = to_pcm_bytes(x), time.monotonic()
        for i in range(0, len(pcm), CHUNK * 2):
            await self.session.client_audio(pcm[i : i + CHUNK * 2])
            await asyncio.sleep(max(0.0, start + (i / 2 + CHUNK) / RATE - time.monotonic()))

    async def say(self, clip: str, done, timeout: float = 45) -> int:
        """Speak one clip, then keep the quiet microphone open until done(events since then)."""
        x = pad(read_wav(AUDIO / f"{clip}.wav"))
        mark = len(self.events)
        self.replies.user_stops_at(time.monotonic() + speech_end(x))
        await self.stream(x)
        end = time.monotonic() + timeout
        while time.monotonic() < end and not done(self.events[mark:]):
            await self.stream(np.zeros(CHUNK * 5, np.float32))
        while (
            time.monotonic() < end and self.session.clock() < self.session.agent_audio_until + 0.5
        ):
            await self.stream(np.zeros(CHUNK * 5, np.float32))
        return mark

    def said(self, role: str, since: int = 0) -> str:
        return " ".join(
            e["text"]
            for e in self.events[since:]
            if e["type"] == "transcript" and e["role"] == role and e["final"]
        )


def answered(events) -> bool:
    spoke = any(e["type"] == "transcript" and e["role"] == "agent" for e in events)
    return spoke and events[-1]["type"] == "turn_complete"


async def question(lang: str, key: str, settings) -> dict:
    async with Talk(settings) as t:
        await t.say(f"{lang}_{key}", lambda ev: bool(ev) and answered(ev))
        reply = t.said("agent")
        return {
            "language": lang,
            "case": key,
            "heard": t.said("user"),
            "reply": reply,
            "clauses_said": clause_ids_in(reply),
            "clause_ok": bool(set(clause_ids_in(reply)) & set(CLAUSES[key])),
            "reply_language": detect_language(reply),
            "language_ok": detect_language(reply) == QUESTIONS[lang]["want"],
            "reply_ms": t.replies.ms,
            "usage": [e["usage"] for e in t.events if e["type"] == "usage"],
        }


async def action(key: str, settings) -> dict:
    want = ACTIONS[key][1]
    async with Talk(settings) as t:
        ready = lambda ev: any(e.get("pending", {}).get("voice_ready") for e in ev)  # noqa: E731
        await t.say(f"action_{key}", lambda ev: ready(ev) or (bool(ev) and answered(ev)))
        asked = not ready(t.events) and key in ANSWERS
        if asked:
            await t.say(f"answer_{key}", lambda ev: ready(ev) or (bool(ev) and answered(ev)))
        cards = [e["pending"] for e in t.events if e.get("pending", {}).get("voice_ready")]
        out = {"language": "Hinglish action", "case": key, "proposed": bool(cards)}
        out["answered_follow_up"] = asked
        if cards:
            card = cards[-1]
            fields = {"kind": card["kind"], **card["fields"]}
            out |= {
                "fields": fields,
                "match": all(fields.get(k) == v for k, v in want.items()),
                "read_back": card["read_back"],
                "read_back_hindi": card["language"] == "hi",
            }
            done = ("committed", "submitted_for_approval")
            await t.say(
                "action_confirm",
                lambda ev: any(e.get("outcome") in done for e in ev) and answered(ev),
                timeout=25,
            )
        records = t.store.records()
        out |= {
            "committed": bool(records) and out.get("match", False),
            "wrong_committed": len(records) if not out.get("match") else 0,
            "heard": t.said("user"),
            "agent": t.said("agent"),
            "gate": [e["outcome"] for e in t.events if e["type"] == "gate"],
            "reply_ms": t.replies.ms,
            "usage": [e["usage"] for e in t.events if e["type"] == "usage"],
        }
        return out


def table(rows: list[dict]) -> str:
    lines = [
        "| Language | Questions | Right clause said | Reply in the user's language |",
        "|---|---|---|---|",
    ]
    for lang in QUESTIONS:
        rs = [r for r in rows if r["language"] == lang]
        if rs:
            lines.append(
                f"| {lang} | {len(rs)} | {sum(r['clause_ok'] for r in rs)}/{len(rs)} "
                f"| {sum(r['language_ok'] for r in rs)}/{len(rs)} |"
            )
    acts = [r for r in rows if r["language"] == "Hinglish action"]
    if acts:
        lines += [
            "",
            "| Hinglish actions | Right fields read back | Read-back in Hindi | Committed by voice "
            "| Wrong actions committed |",
            "|---|---|---|---|---|",
            f"| {len(acts)} | {sum(bool(r.get('match')) for r in acts)}/{len(acts)} "
            f"| {sum(bool(r.get('read_back_hindi')) for r in acts)}/{len(acts)} "
            f"| {sum(r['committed'] for r in acts)}/{len(acts)} "
            f"| **{sum(r['wrong_committed'] for r in acts)}** |",
        ]
    return "\n".join(lines)


async def main_async(args) -> int:
    plan = [(lang, key) for lang in args.languages for key in CLAUSES]
    plan += [("action", key) for key in ACTIONS] if args.actions else []
    print(f"{len(plan)} sessions, live model. Estimated USD {len(plan) * 0.015:.2f}.")
    if args.estimate:
        return 0
    make_audio()
    settings, rows, sem = load_settings(), [], asyncio.Semaphore(args.parallel)

    async def one(lang, key):
        async with sem:
            try:
                r = await (
                    action(key, settings) if lang == "action" else question(lang, key, settings)
                )
            except Exception as exc:  # recorded, never hidden
                r = {"language": "Hinglish action" if lang == "action" else lang, "case": key,
                     "error": repr(exc), "clause_ok": False, "language_ok": False,
                     "committed": False, "wrong_committed": 0}  # fmt: skip
            rows.append(r)
            keys = ("language", "case", "clause_ok", "language_ok", "match", "committed", "error")
            print({k: r[k] for k in keys if k in r}, flush=True)

    await asyncio.gather(*(one(*p) for p in plan))
    rows.sort(key=lambda r: (r["language"], r["case"]))
    name = f"languages-live-{time.strftime('%Y%m%d-%H%M%S')}"
    RESULTS.mkdir(parents=True, exist_ok=True)
    (RESULTS / f"{name}.jsonl").write_text(
        "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8"
    )
    md = table(rows)
    (RESULTS / f"{name}.md").write_text(md + "\n", encoding="utf-8")
    print(md)
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--languages", nargs="*", choices=list(QUESTIONS), default=list(QUESTIONS))
    ap.add_argument("--actions", action=argparse.BooleanOptionalAction, default=True)
    ap.add_argument("--parallel", type=int, default=3)
    ap.add_argument("--estimate", action="store_true")
    return asyncio.run(main_async(ap.parse_args()))


if __name__ == "__main__":
    sys.exit(main())
