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
from typing import Any

from app.config import load_settings
from app.gate.actions import FIELD_MODELS, ActionKind
from app.gate.gate import ConfirmationGate, GateResult, Outcome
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
REPEAT_SECONDS = 2.5  # ADK can resend a finished user transcript; the same text again is dropped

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
        self.policies_in_prompt = bool(load_settings().policies_in_prompt)
        self.ctx = SessionContext(session_id=session_id, employee_id=employee_id)
        self.toolbox = ToolBox(
            gate=gate,
            search=lambda q: [h.to_dict() for h in index.search(q, k=4)],
            lookup_employee=directory.employee_view,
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
            session._last_search = result["clauses"]
            await session.emit({"type": "clauses", "query": query, "clauses": result["clauses"]})
            return result

        async def get_employee(employee_id: str = "") -> dict:
            """Look up an employee: role, approval limit, exception ceiling, reporting line.

            Args:
                employee_id: Employee id such as E201. Empty means the current user.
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
                clause_id: The policy clause the action relies on, for example PRC-4.2.
                vendor: Exact vendor name (log_spend_exception).
                amount_inr: Amount in rupees as a whole number, for example 230000.
                category: Optional. The server fills it from the vendor or the clause.
                justification: Why the exception is needed (log_spend_exception).
                summary: What happened (file_compliance_ticket) or the case (request_approval).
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
            return await session.propose(action, given)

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
        else:
            await self.emit(
                {
                    "type": "gate",
                    "outcome": out["status"],
                    "message": out["instruction"],
                    "errors": out.get("errors"),
                }
            )
        return out

    def _card(self, pending) -> dict[str, Any]:
        if not pending:
            return {}
        d = pending.to_dict()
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
        spec = SessionSpec(
            session_id=self.session_id,
            employee=view,
            system_prompt=build_instruction(view, include_policies=self.policies_in_prompt),
            tools=self.tools(),
            vocabulary=vocabulary,
        )
        self.link = await self.link_factory(spec)

    async def run(self) -> None:
        """Consume model events until the link closes."""
        assert self.link is not None
        async for event in self.link.events():
            try:
                await self._on_event(event)
            except Exception:  # keep the conversation alive; the gate state is already safe
                log.exception("error handling %r", event)
                await self.emit({"type": "error", "message": "internal error"})

    async def close(self) -> None:
        if self.link:
            with contextlib.suppress(Exception):
                await self.link.close()

    # ------------------------------------------------------------------ from the client

    async def client_audio(self, pcm16k: bytes) -> None:
        self._levels.append((self.clock(), level_db(pcm16k)))
        if self.link:
            await self.link.send_audio(pcm16k)

    async def client_message(self, msg: dict[str, Any]) -> None:
        kind = msg.get("type")
        if kind == "text" and msg.get("text", "").strip():
            text = msg["text"].strip()[:500]
            await self.emit(
                {"type": "transcript", "role": "user", "text": text, "final": True, "typed": True}
            )
            await self._send_model(f"{TYPED_PREFIX} {text}")
        elif kind == "confirm":
            result = self.gate.on_button_confirm(
                self.session_id, str(msg.get("action_id", "")), str(msg.get("fields_hash", ""))
            )
            await self._after_gate(result, via="the on-screen Confirm button")
        elif kind == "cancel":
            result = self.gate.on_button_cancel(self.session_id, str(msg.get("action_id", "")))
            await self._after_gate(result, via="the on-screen Cancel button")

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
        self._turn_open = not isinstance(event, TurnComplete | Usage)
        match event:
            case AgentAudio(data=data):
                now = self.clock()
                seconds = len(data) / AGENT_AUDIO_BYTES_PER_SECOND
                self.agent_audio_until = max(now, self.agent_audio_until) + seconds
                await self.emit_audio(data)
            case UserTranscript(text=text, finished=finished):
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
        utterance = [d for t, d in self._levels if started - LEVEL_UTTERANCE_LEAD <= t <= now]
        background = [d for t, d in self._levels if started - far <= t < started - near]
        if len(utterance) < 5 or len(background) < 10:
            return None
        return _p90(utterance) - _p90(background)

    def began_during_agent_audio(self, started: float | None) -> bool:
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
                    "message": "Echo of the agent's own voice. Ignored.",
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
            "message": result.message,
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
            await self._send_model(f"{SERVER_PREFIX} ({via}) {result.message}")

    async def _send_model(self, text: str) -> None:
        if self.link:
            async with self._lock:
                await self.link.send_text(text)
