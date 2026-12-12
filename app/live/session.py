"""One live conversation: client <-> server <-> model, with the gate in the middle.

Routing rules (the heart of "the model cannot confirm"):
- UserTranscript (input transcription of the user's audio) -> gate.on_user_transcript
- AgentTranscript (what the model says)                     -> gate.on_model_output (log only)
- Tool calls                                                -> the three tools below, nothing else
- Confirm / cancel button from the user's page              -> gate.on_button_confirm / cancel
- Typed text from the page                                  -> model only, never the gate
A proposal becomes voice-confirmable when the model's turn that carried the read-back ends.

Echo defence: the session knows when the agent's audio is playing on the client (it sends it, at
a fixed rate) and what the agent said recently, and passes both to the gate with every user
utterance. See ConfirmationGate.on_user_transcript.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import math
import re
import time
from array import array
from collections import deque
from collections.abc import Awaitable, Callable
from dataclasses import replace
from typing import Any

from app.config import load_settings
from app.gate.actions import FIELD_MODELS, ActionKind
from app.gate.gate import ConfirmationGate, GateResult, Outcome
from app.gate.utterance import Reply, detect_language, parse_reply
from app.live.link import (
    AgentAudio,
    AgentTranscript,
    Interrupted,
    LinkError,
    LinkFactory,
    ModelLink,
    SessionSpec,
    TurnComplete,
    Usage,
    UserTranscript,
)
from app.live.noise_gate import NoiseGate
from app.live.prompt import SERVER_PREFIX, TYPED_PREFIX, build_instruction
from app.policy.directory import Directory
from app.policy.search import ClauseIndex
from app.tools import SessionContext, ToolBox

log = logging.getLogger(__name__)

Emit = Callable[[dict[str, Any]], Awaitable[None]]
EmitAudio = Callable[[bytes], Awaitable[None]]

# "PRC 4.2", "PRC-4.2", "PRC 4 point 2", and "TRV 3 3" (how transcription sometimes writes 3.3)
CLAUSE_IN_SPEECH = re.compile(
    r"\b(PRC|DSH|TRV)[\s\-.]*(\d+(?:\s*(?:\.|point)\s*\d+|\s+\d{1,2}\b)?)", re.I
)
MIN_READ_BACK_CHARS = 20  # the model must have said something after proposing
AGENT_AUDIO_BYTES_PER_SECOND = 24_000 * 2  # Gemini Live speaks 24 kHz, 16-bit mono PCM
ECHO_TAIL_SECONDS = 0.7  # a speaker's echo and the room keep going a little after playback
RECENT_AGENT_SECONDS = 45.0  # how far back an echo is compared with the agent's speech
LEVEL_UTTERANCE_LEAD = 2.0  # the transcript's first words arrive after the speech starts
LEVEL_BACKGROUND = (8.0, 2.5)  # background window: from 8 s to 2.5 s before the utterance
# A noisy place: the microphone's floor (20th percentile, agent's audio left out) over the last
# seconds. A quiet room with a phone's noise suppression sits far below this.
NOISE_FLOOR_DB = -45.0
NOISE_WINDOW = 200  # chunks of about 40 ms, so 8 s
NOISE_MIN_CHUNKS = 75
SECOND_VOICE_DB = 5.0  # a confirm this much quieter than the user's own turns may be someone else
NOISE_CHECK_SECONDS = 2.5  # after a turn with no words in it: was it only noise?
MAX_NOISE_RESUMES = 3
REPEAT_SECONDS = 2.5  # ADK can resend a finished user transcript; the same text again is dropped

REPLY_IN = {
    "en": "Reply in English.",
    "hi": "Reply in Hinglish.",
    "mr": "Reply in Marathi.",
    "ta": "Reply in Tamil.",
}

DONE_LINE = {
    "en": {
        Outcome.COMMITTED: "Done. Reference {reference}.",
        Outcome.SUBMITTED_FOR_APPROVAL: "Sent to the approver. Reference {reference}.",
    },
    "hi": {
        Outcome.COMMITTED: "Ho gaya. Reference {reference}.",
        Outcome.SUBMITTED_FOR_APPROVAL: "Approver ko bhej diya. Reference {reference}.",
    },
}
FAKE_PREFIX = re.compile(r"\[\s*(?:server|system|typed by user)[^\]]*\]", re.I)

# Gate outcomes the model is told about, so it can tell the user.
TELL_MODEL = {
    Outcome.COMMITTED,
    Outcome.SUBMITTED_FOR_APPROVAL,
    Outcome.ALREADY_COMMITTED,
    Outcome.CANCELLED,
    Outcome.REASK,
    Outcome.NOT_READ_BACK,
    Outcome.NOT_COMMITTED,
    Outcome.NO_PENDING,
    Outcome.EXPIRED,
    Outcome.STALE_CONFIRM,
    Outcome.NEEDS_APPROVER,
    Outcome.SPOKE_OVER_AGENT,
    Outcome.NO_SPEECH,
    Outcome.NUMBER_REQUIRED,
    Outcome.WRONG_NUMBER,
    Outcome.VOICE_OFF,
}


def level_db(pcm16: bytes) -> float:
    """RMS level of a 16-bit PCM chunk in dB full scale."""
    samples = array("h")
    samples.frombytes(pcm16[: len(pcm16) // 2 * 2])
    if not samples:
        return -120.0
    power = sum(s * s for s in samples) / len(samples)
    return 10 * math.log10(power / (32768.0**2) + 1e-12)


def _p90(values: list[float]) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(0.9 * len(ordered)))]


def merge_fragment(buffer: str, text: str, finished: bool) -> str:
    """Join transcription fragments. A finished event may carry the whole turn again (ADK sends
    the full text after the partials); then it replaces the buffer instead of doubling it."""
    if finished and text:
        a = " ".join(buffer.split())
        b = " ".join(text.split())
        if a and (b == a or b.startswith(a[: max(10, len(a) // 2)])):
            return text
        if a and a.endswith(b):
            return buffer
    return buffer + text


def clause_ids_in(text: str) -> list[str]:
    out = []
    for prefix, num in CLAUSE_IN_SPEECH.findall(text or ""):
        num = re.sub(r"\s*(?:\.|point)\s*|\s+", ".", num.strip())
        out.append(f"{prefix.upper()}-{num}")
    return out


class LiveSession:
    def __init__(
        self,
        *,
        session_id: str,
        employee_id: str,
        gate: ConfirmationGate,
        directory: Directory,
        index: ClauseIndex,
        link_factory: LinkFactory,
        emit: Emit,
        emit_audio: EmitAudio,
        after_commit: Callable[[dict[str, Any]], Awaitable[None]] | None = None,
        voice_number: str | None = None,
    ) -> None:
        self.session_id = session_id
        self.employee_id = employee_id
        self.gate = gate
        self.directory = directory
        self.index = index
        self.link_factory = link_factory
        self.emit = emit
        self.emit_audio = emit_audio
        self.after_commit = after_commit
        settings = load_settings()
        self.policies_in_prompt = bool(settings.policies_in_prompt)
        self.voice_number = voice_number or settings.voice_number
        self.noise_gate = NoiseGate() if settings.noise_gate else None
        self._talked = False  # the conversation has begun: too late to change turn detection
        self._spec: SessionSpec | None = None
        self._reader: asyncio.Task | None = None
        self._turn_span: tuple[float, float] | None = None  # the user's last turn, by our gate
        self._turn_over_agent = False
        self._turn_words = False  # the model transcribed something in that turn
        self._turn_cut_agent = False  # that turn interrupted the agent
        self._noise_check_at: float | None = None
        self._noise_resumes = 0
        self.shop_floor = False  # the user's own switch on the page
        self._room: deque[float] = deque(maxlen=NOISE_WINDOW)  # levels without the agent's audio
        self._user_levels: deque[float] = deque(maxlen=12)
        self._number_note: str | None = None
        self.language = "en"  # the user's, from their latest turn that was long enough to tell
        self.latencies_ms: list[int] = []  # measured on the page: see client_message
        self.ctx = SessionContext(session_id=session_id, employee_id=employee_id)
        self.toolbox = ToolBox(
            gate=gate,
            search=lambda q: [h.to_dict() for h in index.search(q, k=4)],
            lookup_employee=directory.employee_view,
            number_required=lambda: self.number_reason() is not None,
            language=self.user_language,
        )
        self.link: ModelLink | None = None
        self._user_buf = ""
        self._agent_buf = ""
        self._awaiting_read_back: str | None = None
        self._said_since_propose = 0
        self._last_search: list[dict[str, Any]] = []
        self._lock = asyncio.Lock()
        self.clock = time.monotonic
        self.agent_audio_until = 0.0  # when the client will finish playing the agent's audio
        self._user_started: float | None = None
        self._agent_said: deque[tuple[float, str]] = deque(maxlen=20)
        self._last_user: tuple[float, str] = (float("-inf"), "")
        self._turn_open = False
        self._levels: deque[tuple[float, float]] = deque(maxlen=4000)  # (time, dB) per chunk
        self._last_event = 0.0

    # ------------------------------------------------------------------ tools for the model

    def tools(self) -> dict[str, Callable[..., Any]]:
        session = self

        async def search_policy(query: str) -> dict:
            """Search the company policies. Returns the most relevant clauses with their ids.

            Args:
                query: What to look for, in plain words, including key facts.
            """
            result = session.toolbox.dispatch(session.ctx, "search_policy", {"query": query})
            result["reply_language"] = session.reply_in()
            session._last_search = result["clauses"]
            await session.emit({"type": "clauses", "query": query, "clauses": result["clauses"]})
            return result

        async def get_employee(employee_id: str = "") -> dict:
            """Look up an employee: role, approval limit, exception ceiling, reporting line.

            Args:
                employee_id: Employee id such as E999. Empty means the current user.
            """
            return session.toolbox.dispatch(
                session.ctx, "get_employee", {"employee_id": employee_id or None}
            )

        async def propose_action(
            action: str,
            clause_id: str,
            vendor: str = "",
            amount_inr: int = 0,
            category: str = "",
            justification: str = "",
            summary: str = "",
            severity: str = "",
            approver_id: str = "",
            subject: str = "",
        ) -> dict:
            """Prepare an action for the user to confirm. It does NOT perform the action. The server
            stores it and returns a read_back text that you must say word for word.

            Args:
                action: One of log_spend_exception, file_compliance_ticket, request_approval.
                clause_id: The policy clause the action relies on, for example PRC-6.1.
                vendor: Exact vendor name (log_spend_exception).
                amount_inr: Amount in rupees as a whole number, for example 75000.
                category: Optional. The server fills it from the vendor or the clause.
                justification: Why the exception is needed, in at most 10 words
                    (log_spend_exception).
                summary: What happened (file_compliance_ticket), or what is needed and why
                    (request_approval). Facts only: no limits, clauses or rules.
                severity: low, medium or high (file_compliance_ticket).
                approver_id: Employee id of the approver (request_approval).
                subject: Short subject line (request_approval).
            """
            given = {
                "clause_id": clause_id,
                "vendor": vendor,
                "amount_inr": amount_inr,
                "category": category,
                "justification": justification,
                "summary": summary,
                "severity": severity,
                "approver_id": approver_id,
                "subject": subject,
            }
            out = await session.propose(action, given)
            return out | {"reply_language": session.reply_in()}

        return {
            "search_policy": search_policy,
            "get_employee": get_employee,
            "propose_action": propose_action,
        }

    async def propose(self, action: str, given: dict[str, Any]) -> dict[str, Any]:
        try:
            allowed = set(FIELD_MODELS[ActionKind(action)].model_fields)
        except ValueError:
            allowed = set()
        # Keep only the fields this action has; empty values are left out so validation can
        # name what is missing.
        fields = {k: v for k, v in given.items() if k in allowed and v not in ("", 0, None)}
        fields = self.directory.complete_fields(action, fields, self.employee_id)
        out = self.toolbox.dispatch(
            self.ctx, "propose_action", {"action": action, "fields": fields}
        )
        if out["status"] == str(Outcome.PROPOSED):
            pending = self.gate.store.get_pending(out["action_id"])
            if self._awaiting_read_back != out["action_id"]:
                self._awaiting_read_back = out["action_id"]
                self._said_since_propose = 0
            await self.emit({"type": "pending", "pending": self._card(pending)})
        elif out["status"] != str(Outcome.ALREADY_COMMITTED):
            await self.emit(
                {
                    "type": "gate",
                    "outcome": out["status"],
                    "message": self.toolbox.last.user_text,
                }
            )
        return out

    def _card(self, pending) -> dict[str, Any]:
        if not pending:
            return {}
        # The only place the number on the screen leaves the server: the user's own card.
        d = pending.public_dict()
        d["screen_number"] = pending.screen_number if pending.state.is_open else None
        d["seconds_left"] = max(0, round(pending.expires_at - self.gate.clock()))
        d["voice_ready"] = pending.state.value == "read_back"
        return d

    # ------------------------------------------------------------------ lifecycle

    async def start(self) -> None:
        view = self.directory.employee_view(self.employee_id)
        vocabulary = (
            sorted(self.directory.vendors)
            + [e["name"] for e in self.directory.employees.values()]
            + ["lakh", "crore", "spend exception", "compliance ticket"]
        )
        self._spec = SessionSpec(
            session_id=self.session_id,
            employee=view,
            system_prompt=build_instruction(view, include_policies=self.policies_in_prompt),
            tools=self.tools(),
            vocabulary=vocabulary,
        )
        self.link = await self.link_factory(self._spec)

    async def run(self) -> None:
        """Consume model events until the link closes."""
        link = None
        while self.link is not link:  # a second time only after use_own_turns()
            link = self.link
            self._reader = asyncio.create_task(self._read(link))
            try:
                await asyncio.wait([self._reader])
            finally:
                self._reader.cancel()  # also when run() itself is cancelled

    async def _read(self, link: ModelLink) -> None:
        async for event in link.events():
            if link is not self.link:
                return
            try:
                await self._on_event(event)
            except Exception:  # keep the conversation alive; the gate state is already safe
                log.exception("error handling %r", event)
                await self.emit({"type": "error", "message": "internal error"})

    async def use_own_turns(self, own: bool = True) -> None:
        """A noisy place, before the first turn: start the model session again with our server
        marking the user's turns (or, in babble, without that). Once people are talking the
        session is never restarted."""
        if not self.noise_gate or self._talked or not self._spec:
            return
        if own == self.noise_gate.own_turns or (own and not self.noise_gate.steady):
            return
        old = self.link
        self._spec = replace(self._spec, own_turns=own)
        self.noise_gate.own_turns = own
        self.link = await self.link_factory(self._spec)
        if old:
            await old.close()
        if self._reader:
            self._reader.cancel()  # the old session can take seconds to end; do not wait for it

    async def close(self) -> None:
        if self.link:
            with contextlib.suppress(Exception):
                await self.link.close()

    # ------------------------------------------------------------------ from the client

    async def client_audio(self, pcm16k: bytes) -> None:
        now, level = self.clock(), level_db(pcm16k)
        self._levels.append((now, level))
        if now > self.agent_audio_until + ECHO_TAIL_SECONDS:
            self._room.append(level)
            if len(self._levels) % 25 == 0 or len(self._levels) == self._levels.maxlen:
                await self._update_number_rule()
        if not self.link:
            return
        if not self.noise_gate:
            await self.link.send_audio(pcm16k)
            return
        if self.noise_gate.noisy and self.noise_gate.judged:
            # Until the first turn: own turns in steady noise, the model's detection in babble.
            await self.use_own_turns(self.noise_gate.steady)
        chunks, turn = self.noise_gate.push(pcm16k, level, strict=now < self.agent_audio_until)
        own = self.noise_gate.own_turns
        if own and turn == "start":
            self._turn_span = (now - 0.04 * len(chunks), now)
            self._turn_over_agent = now < self.agent_audio_until + ECHO_TAIL_SECONDS
            self._turn_words = self._turn_cut_agent = False
            self._noise_check_at = None
            await self.link.mark_turn(True)
        elif own and self.noise_gate.open and self._turn_span:
            self._turn_span = (self._turn_span[0], now)
        for chunk in chunks:
            await self.link.send_audio(chunk)
        if own and turn == "end":
            await self.link.mark_turn(False)
            self._noise_check_at = now + NOISE_CHECK_SECONDS
        if self._noise_check_at and now >= self._noise_check_at:
            self._noise_check_at = None
            await self._resume_after_noise()

    async def _resume_after_noise(self) -> None:
        """A bang or a voice in the crowd opened our gate, but nobody said anything to us. If that
        cut the agent off, it would wait for ever: tell it to carry on."""
        waiting = self._awaiting_read_back
        silent = self.clock() > self.agent_audio_until
        if self._turn_words or self._user_buf or not silent:
            self._noise_resumes = 0 if self._turn_words else self._noise_resumes
            return
        if not (self._turn_cut_agent or waiting) or self._noise_resumes >= MAX_NOISE_RESUMES:
            return
        self._noise_resumes += 1
        pending = self.gate.store.get_pending(waiting) if waiting else None
        if pending and pending.state.is_open:
            what = f"Say the read-back again from the start, word for word: {pending.speech}"
        else:
            what = "Say your last answer again, in one short sentence."
        await self._send_model(f"{SERVER_PREFIX} That was background noise, not the user. {what}")

    async def client_message(self, msg: dict[str, Any]) -> None:
        kind = msg.get("type")
        if kind == "text" and msg.get("text", "").strip():
            self._talked = True
            text = msg["text"].strip()[:500]
            await self.emit(
                {"type": "transcript", "role": "user", "text": text, "final": True, "typed": True}
            )
            # A typed line cannot pass for one of ours ("[server] Done. Reference ...").
            plain = FAKE_PREFIX.sub("(not a server message)", text)
            await self._send_model(f"{TYPED_PREFIX} {plain}")
        elif kind == "confirm":
            result = self.gate.on_button_confirm(
                self.session_id, str(msg.get("action_id", "")), str(msg.get("fields_hash", ""))
            )
            await self._after_gate(result, via="the on-screen Confirm button")
        elif kind == "latency":
            # End of the user's speech (microphone level) to the first agent audio played, as the
            # page measured it. Kept for the log and the published numbers; nothing depends on it.
            ms = msg.get("ms")
            if isinstance(ms, int) and not isinstance(ms, bool) and 0 <= ms <= 60_000:
                self.latencies_ms.append(ms)
                self.gate.audit.append(
                    {
                        "ts": self.gate.clock(),
                        "event": "latency",
                        "outcome": "measured",
                        "session_id": self.session_id,
                        "source": "page",
                        "ms": ms,
                    }
                )
        elif kind == "shop_floor":
            self.shop_floor = bool(msg.get("on"))
            if self.shop_floor:
                await self.use_own_turns()
            await self._update_number_rule()
        elif kind == "cancel":
            result = self.gate.on_button_cancel(self.session_id, str(msg.get("action_id", "")))
            await self._after_gate(result, via="the on-screen Cancel button")

    # ------------------------------------------------------------------ number on the screen

    def noise_floor_db(self) -> float | None:
        if len(self._room) < NOISE_MIN_CHUNKS:
            return None
        ordered = sorted(self._room)
        return ordered[len(ordered) // 5]

    def number_reason(self) -> str | None:
        """Why a voice confirm needs the number on the screen right now. None: it does not."""
        if self.voice_number == "off":
            return None
        if self.voice_number == "always":
            return "always on"
        if self.shop_floor:
            return "shop-floor mode"
        floor = self.noise_floor_db()
        return "background noise" if floor is not None and floor > NOISE_FLOOR_DB else None

    async def _update_number_rule(self) -> None:
        """Tell the page when the rule changes, and upgrade an action that is already waiting."""
        reason = self.number_reason()
        if reason != self._number_note:
            self._number_note = reason
            await self.emit({"type": "voice_number", "on": reason is not None, "reason": reason})
        if reason:
            await self._require_number(reason)

    async def _require_number(self, reason: str) -> None:
        pending = self.gate.store.open_pending(self.session_id)
        if pending and self.gate.require_number(self.session_id, pending.action_id, reason):
            await self.emit(
                {
                    "type": "pending",
                    "pending": self._card(self.gate.store.get_pending(pending.action_id)),
                }
            )

    def user_language(self) -> str:
        """The language for the next read-back. A tool call can arrive before the transcript of
        the turn that caused it is final, so the unfinished part counts too."""
        return detect_language(self._user_buf) or self.language

    def reply_in(self) -> str:
        return REPLY_IN.get(self.user_language(), REPLY_IN["en"])

    def done_line(self, result: GateResult) -> str:
        """After a commit the agent says one short line, written here, in the user's language."""
        lines = DONE_LINE.get(self.user_language(), {})
        if result.outcome not in lines:
            return self.reply_in()
        return f'Say only: "{lines[result.outcome].format(reference=result.reference)}"'

    def _utterance_db(self, started: float | None) -> float | None:
        if started is None:
            return None
        levels = [d for t, d in self._levels if t >= started - LEVEL_UTTERANCE_LEAD]
        return _p90(levels) if len(levels) >= 5 else None

    async def _check_second_voice(self, text: str, level: float | None) -> None:
        """A confirm much quieter than the user's own turns may be someone else in the room."""
        if level is None:
            return
        reply, number = parse_reply(text)
        if reply is Reply.CONFIRM and self.voice_number == "noisy" and self._user_levels:
            usual = sorted(self._user_levels)[len(self._user_levels) // 2]
            if level < usual - SECOND_VOICE_DB:
                await self._require_number("a quieter second voice")
                return
        if len(text.split()) >= 3 or number:
            self._user_levels.append(level)

    # ------------------------------------------------------------------ from the model

    def busy(self) -> bool:
        """True while ending the session would cut something: an action waiting for the
        user, the agent's audio still playing, a turn in flight, or events seconds ago."""
        now = self.clock()
        return (
            self.gate.store.open_pending(self.session_id) is not None
            or now < self.agent_audio_until + 1.0
            or self._turn_open
            or now - self._last_event < 2.0
        )

    async def _on_event(self, event) -> None:
        self._last_event = self.clock()
        if isinstance(event, UserTranscript | AgentTranscript | AgentAudio):
            self._talked = True
        self._turn_open = not isinstance(event, TurnComplete | Usage)
        match event:
            case AgentAudio(data=data):
                now = self.clock()
                seconds = len(data) / AGENT_AUDIO_BYTES_PER_SECOND
                self.agent_audio_until = max(now, self.agent_audio_until) + seconds
                await self.emit_audio(data)
            case UserTranscript(text=text, finished=finished):
                if text:
                    self._turn_words = True
                    if self.noise_gate and self.noise_gate.own_turns:
                        self.noise_gate.learn_user()
                if not self._user_buf and text:
                    self._user_started = self.clock()
                self._user_buf = merge_fragment(self._user_buf, text or "", finished)
                await self.emit(
                    {"type": "transcript", "role": "user", "text": self._user_buf, "final": False}
                )
                if finished:
                    await self._flush_user()
            case AgentTranscript(text=text, finished=finished):
                await self._flush_user()  # the user's turn is over once the agent speaks
                if text:
                    before = len(self._agent_buf)
                    self._agent_buf = merge_fragment(self._agent_buf, text, finished)
                    if self._awaiting_read_back:
                        self._said_since_propose += max(0, len(self._agent_buf) - before)
                await self.emit(
                    {
                        "type": "transcript",
                        "role": "agent",
                        "text": self._agent_buf,
                        "final": False,
                        "clauses": clause_ids_in(self._agent_buf),
                    }
                )
                if finished:
                    await self._flush_agent()
            case TurnComplete(idle=idle):
                await self._flush_user()
                await self._flush_agent()
                if self._awaiting_read_back and self._said_since_propose >= MIN_READ_BACK_CHARS:
                    action_id, self._awaiting_read_back = self._awaiting_read_back, None
                    self.gate.mark_read_back(self.session_id, action_id)
                    await self.emit(
                        {
                            "type": "pending",
                            "pending": self._card(self.gate.store.get_pending(action_id)),
                        }
                    )
                await self.emit({"type": "turn_complete", "idle": idle})
            case Interrupted():
                # The client drops its queued audio on this event.
                self.agent_audio_until = min(self.agent_audio_until, self.clock())
                await self._flush_agent()
                # The user cut the read-back short, so it has not been given: the action stays
                # unconfirmable until a whole read-back has been spoken.
                self._said_since_propose = 0
                self._turn_cut_agent = True
                if not (self.noise_gate and self.noise_gate.own_turns):
                    self._turn_words = bool(self._user_buf)
                    self._noise_check_at = self.clock() + NOISE_CHECK_SECONDS + 1
                await self.emit({"type": "interrupted"})
            case Usage(data=data):
                await self.emit({"type": "usage", "usage": data})
            case LinkError(message=message, fatal=fatal):
                await self.emit({"type": "error", "message": message, "fatal": fatal})

    def recent_agent_speech(self) -> str:
        cutoff = self.clock() - RECENT_AGENT_SECONDS
        said = [t for at, t in self._agent_said if at >= cutoff]
        return " ".join([*said, self._agent_buf])

    def speech_margin_db(self, started: float | None) -> float | None:
        """How far the microphone level rose for this utterance above the background before it
        (90th percentile against 90th percentile). None without enough audio to judge."""
        if started is None:
            return None
        now = self.clock()
        far, near = LEVEL_BACKGROUND
        begin, end = started - LEVEL_UTTERANCE_LEAD, now
        before, after = started - far, started - near
        middle = False
        if self._turn_span and started - self._turn_span[1] < 6.0:
            # Our own gate heard this turn: its times are exact, however late the transcript is.
            begin, end = self._turn_span
            before, after = begin - (far - near), begin
            middle = True  # the gate has already checked the rise; a bang is not the background
        utterance = [d for t, d in self._levels if begin <= t <= end]
        background = [d for t, d in self._levels if before <= t < after]
        if len(utterance) < 5 or len(background) < 10:
            return None
        usual = sorted(background)[len(background) // 2] if middle else _p90(background)
        return _p90(utterance) - usual

    def began_during_agent_audio(self, started: float | None) -> bool:
        if started is not None and self._turn_span and started - self._turn_span[1] < 6.0:
            return self._turn_over_agent  # when they spoke, not when it was written down
        return started is not None and started < self.agent_audio_until + ECHO_TAIL_SECONDS

    async def _flush_user(self) -> None:
        text, self._user_buf = self._user_buf.strip(), ""
        started, self._user_started = self._user_started, None
        if not text:
            return
        now = self.clock()
        last_at, last_text = self._last_user
        if text == last_text and now - last_at < REPEAT_SECONDS:
            return  # the same turn delivered twice, not the user speaking twice
        self._last_user = (now, text)
        self.language = detect_language(text) or self.language
        await self._check_second_voice(text, self._utterance_db(started))
        result = self.gate.on_user_transcript(
            self.session_id,
            text,
            agent_speech=self.recent_agent_speech(),
            during_agent_audio=self.began_during_agent_audio(started),
            speech_margin_db=self.speech_margin_db(started),
        )
        event = {"type": "transcript", "role": "user", "text": text, "final": True}
        if result.outcome is Outcome.ECHO:
            event["echo"] = True
        await self.emit(event)
        await self._after_gate(result, via="voice")

    async def _flush_agent(self) -> None:
        text, self._agent_buf = self._agent_buf.strip(), ""
        if not text:
            return
        self._agent_said.append((self.clock(), text))
        self.gate.on_model_output(self.session_id, text)
        await self.emit(
            {
                "type": "transcript",
                "role": "agent",
                "text": text,
                "final": True,
                "clauses": clause_ids_in(text),
            }
        )

    async def _after_gate(self, result: GateResult, via: str) -> None:
        if result.outcome is Outcome.IGNORED:
            return
        if result.outcome is Outcome.ECHO:
            await self.emit(
                {
                    "type": "gate",
                    "outcome": str(result.outcome),
                    "message": result.user_text,
                    "via": via,
                }
            )
            return
        closed = (Outcome.CANCELLED, Outcome.COMMITTED, Outcome.SUBMITTED_FOR_APPROVAL)
        if result.action_id == self._awaiting_read_back and result.outcome in closed:
            self._awaiting_read_back = None
        event = {
            "type": "gate",
            "outcome": str(result.outcome),
            "message": result.user_text,
            "reference": result.reference,
            "via": via,
        }
        if result.pending:
            event["pending"] = self._card(self.gate.store.get_pending(result.action_id))
        if result.reference:
            if result.committed and self.after_commit:
                await self.after_commit(self.gate.store.get_record(result.reference))
            event["record"] = self.gate.store.get_record(result.reference)
        await self.emit(event)
        if result.outcome in TELL_MODEL:
            # One word, "confirm", does not tell the language: say which one the user speaks.
            await self._send_model(
                f"{SERVER_PREFIX} ({via}) {result.message} {self.done_line(result)}"
            )

    async def _send_model(self, text: str) -> None:
        if self.link:
            async with self._lock:
                await self.link.send_text(text)
