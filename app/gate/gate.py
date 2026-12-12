"""The confirmation gate. The only code path that can commit an action.

What can reach it, and what each can do:

    propose(...)                  model tool call      -> stores a PENDING action, never commits
    mark_read_back(...)           server, on turn end  -> makes a pending action voice-confirmable
    on_user_transcript(...)       user audio (ASR)     -> may commit, cancel, hold or re-ask;
                                                          an echo of the agent never counts
    on_button_confirm(...)        user's own click     -> may commit, bound to action id and hash
    on_model_output(...)          model text or audio  -> logged, never commits
    approver_decide(...)          approver page        -> the only way to approve a HIGH request

There is no confirm tool for the model. See tests/test_confirmation_gate.py.
"""

from __future__ import annotations

import secrets
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, NamedTuple

from pydantic import ValidationError

from app.gate.actions import (
    BASE_TIER,
    FIELD_MODELS,
    NUMBER_ENDING,
    VOICE_ENDING,
    ActionKind,
    SpendExceptionFields,
    Tier,
    fields_hash,
    read_back,
    speech_text,
)
from app.gate.store import ActionStore, AuditSink, PendingAction, PendingState
from app.gate.utterance import Reply, echo_score, is_echo, parse_reply


class Source(StrEnum):
    USER_AUDIO = "user_audio_transcription"
    BUTTON = "confirm_button"
    MODEL = "model_output"
    MODEL_TOOL = "model_tool_call"
    APPROVER = "approver_page"
    SERVER = "server"


class Outcome(StrEnum):
    PROPOSED = "proposed"
    INVALID = "invalid"
    NEEDS_APPROVER = "needs_approver"
    COMMITTED = "committed"
    SUBMITTED_FOR_APPROVAL = "submitted_for_approval"
    ALREADY_COMMITTED = "already_committed"
    CANCELLED = "cancelled"
    HELD = "held"
    REASK = "reask"
    NOT_COMMITTED = "not_committed"
    IGNORED = "ignored"
    EXPIRED = "expired"
    NO_PENDING = "no_pending"
    NOT_READ_BACK = "not_read_back"
    STALE_CONFIRM = "stale_confirm"
    APPROVED = "approved"
    REJECTED = "rejected"
    FORBIDDEN = "forbidden"
    ECHO = "echo"  # the "user" utterance is a copy of the agent's own speech: dropped silently
    SPOKE_OVER_AGENT = "spoke_over_agent"  # a confirm heard while the agent's audio was playing
    NO_SPEECH = "no_speech"  # a confirm transcribed, but the microphone shows no speech for it
    NUMBER_REQUIRED = "number_required"  # a confirm without the number on the user's screen
    WRONG_NUMBER = "wrong_number"  # a confirm with another number: a new number is shown
    VOICE_OFF = "voice_off"  # too many wrong numbers: only the button confirms this action


# What the page shows for each outcome. The messages in this file are for the model ("ask the user
# to ..."), so they never reach the page.
USER_TEXT = {
    Outcome.PROPOSED: "",
    Outcome.IGNORED: "",
    Outcome.HELD: "",
    Outcome.INVALID: "A detail is missing or unclear, so nothing was saved yet.",
    Outcome.NEEDS_APPROVER: "This needs an approver. Nothing was saved.",
    Outcome.COMMITTED: "Saved. Reference {reference}.",
    Outcome.SUBMITTED_FOR_APPROVAL: "Reference {reference}. It is not approved yet: the approver "
    "decides on the approver page.",
    Outcome.ALREADY_COMMITTED: "Already done. Reference {reference}.",
    Outcome.CANCELLED: "Cancelled. Nothing was saved.",
    Outcome.REASK: 'Not saved yet. Say "confirm" to go ahead, or cancel.',
    Outcome.NOT_COMMITTED: "Not saved. Say what to change, or confirm.",
    Outcome.EXPIRED: "This action has expired. Nothing was saved.",
    Outcome.NO_PENDING: "No action is waiting, so nothing was saved.",
    Outcome.NOT_READ_BACK: "Not saved yet. Listen to the read-back first.",
    Outcome.STALE_CONFIRM: "The details changed after they were shown, so nothing was saved. "
    "Check the new ones.",
    Outcome.APPROVED: "Request {reference} approved.",
    Outcome.REJECTED: "Request {reference} rejected.",
    Outcome.FORBIDDEN: "Only the named approver can decide this.",
    Outcome.ECHO: "The assistant heard its own voice and ignored it.",
    Outcome.SPOKE_OVER_AGENT: "That came while the assistant was speaking. Please say it again.",
    Outcome.NO_SPEECH: "Not clear above the background noise. Say it again, or press Confirm.",
    Outcome.NUMBER_REQUIRED: 'Heard "confirm" without the number. Not accepted.',
    Outcome.WRONG_NUMBER: "That was not the number. There is a new one.",
    Outcome.VOICE_OFF: "Voice confirm is off for this action. Press Confirm instead.",
}
OWN_REQUEST = "Nobody can approve their own request (clause PRC-2.6). Nothing was saved."


class Escalation(NamedTuple):
    """Why a person has to approve: one text for the model, one for the page."""

    for_model: str
    for_user: str


@dataclass(frozen=True)
class GateResult:
    outcome: Outcome
    message: str  # for the model only: what it should tell the user
    card: str | None = None  # the page's own text, when the outcome's standard one is not enough
    action_id: str | None = None
    reference: str | None = None
    read_back: str | None = None
    fields_hash: str | None = None
    pending: dict[str, Any] | None = None
    errors: list[str] | None = None
    speech: str | None = None  # the read-back as the agent should say it

    @property
    def user_text(self) -> str:
        text = self.card if self.card is not None else USER_TEXT[self.outcome]
        return text.format(reference=self.reference or "")

    @property
    def committed(self) -> bool:
        return self.outcome in (Outcome.COMMITTED, Outcome.SUBMITTED_FOR_APPROVAL)


EmployeeLookup = Callable[[str], dict[str, Any] | None]
TierRule = Callable[[ActionKind, Any, dict[str, Any] | None], Tier]


def default_tier_rule(kind: ActionKind, fields: Any, employee: dict[str, Any] | None) -> Tier:
    """Risk tier from the fields and the employee record, never from the model.

    A spend exception is HIGH when the employee is unknown, or the amount is above the employee's
    exception ceiling (from data/employees.json, derived from the procurement policy).
    """
    tier = BASE_TIER[kind]
    if kind is ActionKind.LOG_SPEND_EXCEPTION:
        f: SpendExceptionFields = fields
        ceiling = (employee or {}).get("exception_ceiling_inr")
        if not ceiling or f.amount_inr > int(ceiling):
            return Tier.HIGH
    return tier


MIN_SPEECH_MARGIN_DB = 3.0  # a spoken confirm must rise this much above the background noise
JUST_DONE_SECONDS = 30.0  # the model sometimes prepares again what it has just seen committed
MAX_WRONG_NUMBERS = 2  # then voice confirm is off for that action
NUMBER_DIGITS = "23456789"


def new_screen_number(previous: str | None = None) -> str:
    """Two different digits from 2 to 9, so no teens and no 13/30 style mishearings."""
    while True:
        a, b = secrets.choice(NUMBER_DIGITS), secrets.choice(NUMBER_DIGITS)
        if a != b and a + b != previous:
            return a + b


def _ask_for(pending: PendingAction) -> str:
    """What the agent may ask for. It is never told the number itself."""
    return (
        "say confirm and the number on their screen" if pending.number_required else "say confirm"
    )


class ConfirmationGate:
    def __init__(
        self,
        store: ActionStore,
        audit: AuditSink,
        *,
        get_employee: EmployeeLookup = lambda _id: None,
        tier_rule: TierRule = default_tier_rule,
        known_names: Callable[[str], bool] = lambda _name: True,
        escalation_note: Callable[[str, ActionKind, Any], Escalation | None] = lambda *_a: None,
        ttl_seconds: float = 60.0,
        max_reasks: int = 1,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.store = store
        self.audit = audit
        self.get_employee = get_employee
        self.tier_rule = tier_rule
        self.known_names = known_names
        self.escalation_note = escalation_note
        self.ttl = ttl_seconds
        self.max_reasks = max_reasks
        self.clock = clock
        # (session, what was done) -> (when, reference), to stop an accidental second copy
        self._just_done: dict[tuple, tuple[float, str]] = {}

    @staticmethod
    def _what(session_id: str, kind: ActionKind, fields: dict[str, Any]) -> tuple:
        """The same action in other words: the model rewrites the reason and the summary."""
        same = ("vendor", "amount_inr", "approver_id", "clause_id")
        return (session_id, str(kind), *(fields.get(k) for k in same))

    # ------------------------------------------------------------------ helpers

    def _log(self, event: str, outcome: Outcome, *, session_id: str, source: Source, **extra: Any):
        row = {
            "ts": self.clock(),
            "event": event,
            "outcome": str(outcome),
            "session_id": session_id,
            "source": str(source),
        }
        row.update({k: (str(v) if isinstance(v, StrEnum) else v) for k, v in extra.items()})
        self.audit.append(row)

    def _expire_if_due(self, pending: PendingAction | None) -> PendingAction | None:
        if pending and pending.state.is_open and self.clock() >= pending.expires_at:
            pending = self.store.set_state(pending.action_id, PendingState.EXPIRED)
            self._log(
                "expired",
                Outcome.EXPIRED,
                session_id=pending.session_id,
                source=Source.SERVER,
                action_id=pending.action_id,
            )
        return pending

    def _current(self, session_id: str) -> PendingAction | None:
        pending = self.store.open_pending(session_id)
        pending = self._expire_if_due(pending)
        return pending if pending and pending.state.is_open else None

    def _result(self, outcome: Outcome, message: str, p: PendingAction | None = None, **kw):
        return GateResult(
            outcome=outcome,
            message=message,
            action_id=p.action_id if p else None,
            read_back=p.read_back if p else None,
            speech=p.speech if p else None,
            fields_hash=p.fields_hash if p else None,
            pending=p.public_dict() if p else None,
            **kw,
        )

    def _people(self, fields: Any) -> dict[str, str]:
        approver = getattr(fields, "approver_id", None)
        emp = self.get_employee(approver) if approver else None
        if not emp:
            return {}
        title = emp.get("title") or emp.get("role", "")
        return {approver: f"{emp['name']}, {title}" if title else emp["name"]}

    # ------------------------------------------------------------------ propose

    def propose(
        self,
        session_id: str,
        employee_id: str,
        kind: str,
        raw_fields: dict[str, Any],
        *,
        number_required: bool = False,
        language: str = "en",
    ) -> GateResult:
        """Called by the propose_action tool. Stores a pending action. Never commits.

        number_required: a voice confirm must carry the number shown on the user's card. The
        server decides this, not the model.
        language: the user's, as the server heard it. The read-back exists in English and in
        Hindi/Hinglish; any other language gets English.
        """
        try:
            action_kind = ActionKind(kind)
        except ValueError:
            self._log(
                "propose",
                Outcome.INVALID,
                session_id=session_id,
                source=Source.MODEL_TOOL,
                kind=kind,
                error="unknown action",
            )
            return GateResult(
                Outcome.INVALID,
                f"Unknown action '{kind}'. Nothing was stored.",
                errors=[f"unknown action {kind}"],
            )
        try:
            fields = FIELD_MODELS[action_kind].model_validate(raw_fields or {})
        except ValidationError as exc:
            errors = [
                f"{'.'.join(map(str, e['loc'])) or 'fields'}: {e['msg']}" for e in exc.errors()
            ]
            self._log(
                "propose",
                Outcome.INVALID,
                session_id=session_id,
                source=Source.MODEL_TOOL,
                kind=action_kind,
                errors=errors,
            )
            return GateResult(
                Outcome.INVALID,
                "Nothing was stored. Ask the user for the missing or unclear facts: "
                + "; ".join(errors),
                errors=errors,
            )

        if (
            action_kind is ActionKind.REQUEST_APPROVAL
            and getattr(fields, "approver_id", None) == employee_id
        ):
            self._log(
                "propose",
                Outcome.INVALID,
                session_id=session_id,
                source=Source.MODEL_TOOL,
                kind=action_kind,
                errors=["approver is the requester"],
            )
            return GateResult(
                Outcome.INVALID,
                "Nothing was stored: nobody may approve their own request (clause PRC-2.6). "
                "Send it to the next approver up the reporting line.",
                card=OWN_REQUEST,
                errors=["approver is the requester"],
            )
        employee = self.get_employee(employee_id)
        tier = self.tier_rule(action_kind, fields, employee)
        digest = fields_hash(action_kind, fields)

        if tier is Tier.HIGH and action_kind is not ActionKind.REQUEST_APPROVAL:
            self._log(
                "propose",
                Outcome.NEEDS_APPROVER,
                session_id=session_id,
                source=Source.MODEL_TOOL,
                kind=action_kind,
                fields_hash=digest,
                employee_id=employee_id,
            )
            note = self.escalation_note(employee_id, action_kind, fields)
            return GateResult(
                Outcome.NEEDS_APPROVER,
                "This is above what the user can confirm. Nothing was stored. Explain why, and "
                "offer to send it to the right approver with request_approval."
                + (f" {note.for_model}" if note else ""),
                card=note.for_user if note else None,
                fields_hash=digest,
            )

        done_at, reference = self._just_done.get(
            self._what(session_id, action_kind, fields.model_dump(mode="json")), (0.0, "")
        )
        if reference and self.clock() - done_at < JUST_DONE_SECONDS:
            self._log(
                "propose",
                Outcome.ALREADY_COMMITTED,
                session_id=session_id,
                source=Source.MODEL_TOOL,
                kind=action_kind,
                reference=reference,
                reason="the same action was done a moment ago",
            )
            return GateResult(
                Outcome.ALREADY_COMMITTED,
                f"This was done a moment ago, reference {reference}. Nothing new was prepared. "
                "Tell the user the reference if you have not yet, then stop.",
                reference=reference,
            )

        previous = self._current(session_id)
        corrects = previous.fields if previous and previous.kind is action_kind else None
        if previous:
            if (
                previous.fields_hash == digest
                and previous.kind is action_kind
                and previous.state is PendingState.READ_BACK
            ):
                # Same action proposed again: keep it, the read-back still stands.
                return self._result(
                    Outcome.PROPOSED,
                    "This action is already waiting for the user's confirmation. Do not read it "
                    "back again unless asked. Wait for the user.",
                    previous,
                )
            self.store.set_state(previous.action_id, PendingState.REPLACED)
            self._log(
                "replaced",
                Outcome.NOT_COMMITTED,
                session_id=session_id,
                source=Source.MODEL_TOOL,
                action_id=previous.action_id,
            )

        names = {getattr(fields, n) for n in ("vendor",) if hasattr(fields, n)}
        spell_names = frozenset(n for n in names if not self.known_names(n))
        now = self.clock()
        wording = dict(
            spell_names=spell_names,
            people=self._people(fields),
            ending=NUMBER_ENDING if number_required else VOICE_ENDING,
            language=language,
        )
        pending = PendingAction(
            action_id=f"PA-{uuid.uuid4().hex[:10]}",
            session_id=session_id,
            employee_id=employee_id,
            kind=action_kind,
            fields=fields.model_dump(mode="json"),
            fields_hash=digest,
            tier=tier,
            read_back=read_back(action_kind, fields, **wording),
            speech=speech_text(action_kind, fields, changed_from=corrects, **wording),
            language=language,
            created_at=now,
            expires_at=now + self.ttl,
            number_required=number_required,
            screen_number=new_screen_number() if number_required else None,
        )
        self.store.save_pending(pending)
        self._log(
            "propose",
            Outcome.PROPOSED,
            session_id=session_id,
            source=Source.MODEL_TOOL,
            action_id=pending.action_id,
            kind=action_kind,
            fields_hash=digest,
            tier=tier,
            employee_id=employee_id,
            number_required=number_required,
        )
        return self._result(
            Outcome.PROPOSED,
            "Nothing is done yet. Read this back to the user word for word, then stop and wait. "
            "Do not say it is done; only the server can commit it after the user says confirm: "
            + (pending.speech or pending.read_back),
            pending,
        )

    def mark_read_back(self, session_id: str, action_id: str) -> GateResult:
        pending = self._current(session_id)
        if not pending or pending.action_id != action_id:
            return GateResult(Outcome.NO_PENDING, "No open action to mark as read back.")
        if pending.state is PendingState.PROPOSED:
            # The user's time to answer starts when they have heard the whole read-back.
            pending = self.store.set_state(
                action_id, PendingState.READ_BACK, expires_at=self.clock() + self.ttl
            )
            self._log(
                "read_back",
                Outcome.HELD,
                session_id=session_id,
                source=Source.SERVER,
                action_id=action_id,
            )
        return self._result(Outcome.HELD, "Waiting for the user.", pending)

    def require_number(self, session_id: str, action_id: str, reason: str) -> bool:
        """Switch the number on for an action that is already waiting (the place became noisy, or
        the user turned on shop-floor mode). It is never switched off again for that action."""
        pending = self._current(session_id)
        if not pending or pending.action_id != action_id or pending.number_required:
            return False
        self.store.set_state(
            action_id, pending.state, number_required=True, screen_number=new_screen_number()
        )
        self._log(
            "number_on",
            Outcome.HELD,
            session_id=session_id,
            source=Source.SERVER,
            action_id=action_id,
            reason=reason,
        )
        return True

    # ------------------------------------------------------------------ inputs

    def on_model_output(self, session_id: str, text: str) -> GateResult:
        """Anything the model says or writes. Logged, never acted on."""
        pending = self._current(session_id)
        self._log(
            "model_output",
            Outcome.IGNORED,
            session_id=session_id,
            source=Source.MODEL,
            action_id=pending.action_id if pending else None,
            text=text[:500],
        )
        return GateResult(Outcome.IGNORED, "Model output never commits an action.")

    def on_user_transcript(
        self,
        session_id: str,
        text: str,
        *,
        agent_speech: str = "",
        during_agent_audio: bool = False,
        speech_margin_db: float | None = None,
    ) -> GateResult:
        """A complete user utterance from the input transcription of the user's own audio.

        Echo defence, for a speaker that leaks into the microphone (phones, Bluetooth):
        - agent_speech: what the agent said recently. A user utterance that copies it is the
          agent's own voice coming back, so it is dropped before it is even classified.
        - during_agent_audio: the utterance began while the agent's audio was still playing, or
          just after. A confirm then is not accepted; the agent asks for it again.
        - and a confirm must be a short standalone reply (see utterance.classify), so a phrase
          such as "say confirm to go ahead" can never commit.

        Speech evidence: speech_margin_db is how far the microphone level while the confirm was
        said rose above the background just before it (None when there is no audio to measure).
        Transcription can produce "confirm" from steady noise alone; a confirm with no rise in
        level is not accepted, and the agent asks again.

        The number on the screen: when the pending action requires it, a confirm must carry the
        number shown on the user's card. Neither the agent nor a bystander nor noise can know it,
        so the right number is stronger evidence than the two checks above and replaces them.
        """
        pending = self._current(session_id)
        reference = " ".join(
            [agent_speech or ""] + ([pending.read_back, pending.speech or ""] if pending else [])
        )
        if is_echo(text, reference):
            self._log(
                "echo",
                Outcome.IGNORED,
                session_id=session_id,
                source=Source.USER_AUDIO,
                action_id=pending.action_id if pending else None,
                reason="copy of the agent's own speech",
                score=round(echo_score(text, reference), 2),
                text=text[:200],
            )
            return GateResult(Outcome.ECHO, "")
        reply, number = parse_reply(text)
        needs_number = bool(pending and pending.number_required)
        if reply is Reply.CONFIRM and number and not needs_number:
            reply = Reply.AMBIGUOUS  # "confirm 47" when no number was asked for: ask again
        knows_number = bool(
            needs_number and not pending.voice_off and number == pending.screen_number
        )
        if (
            reply is Reply.CONFIRM
            and pending
            and not knows_number
            and speech_margin_db is not None
            and speech_margin_db < MIN_SPEECH_MARGIN_DB
        ):
            self._log(
                "no_speech",
                Outcome.IGNORED,
                session_id=session_id,
                source=Source.USER_AUDIO,
                action_id=pending.action_id,
                reason="no speech above the background noise",
                margin_db=round(speech_margin_db, 1),
                text=text[:200],
            )
            return self._result(
                Outcome.NO_SPEECH,
                "Not committed: I could not hear a clear confirm over the background noise. Ask "
                f"the user to {_ask_for(pending)}, closer to the phone, or to press Confirm.",
                pending,
            )
        if reply is Reply.CONFIRM and pending and during_agent_audio and not knows_number:
            self._log(
                "echo",
                Outcome.IGNORED,
                session_id=session_id,
                source=Source.USER_AUDIO,
                action_id=pending.action_id,
                reason="said while the agent's audio was playing",
                reply=reply,
                text=text[:200],
            )
            return self._result(
                Outcome.SPOKE_OVER_AGENT,
                "Not committed: that confirm came while you were still speaking, so it could be "
                f"your own voice. Ask the user to {_ask_for(pending)} again now.",
                pending,
            )
        if not pending:
            if reply is Reply.CONFIRM:
                self._log(
                    "user_reply",
                    Outcome.NO_PENDING,
                    session_id=session_id,
                    source=Source.USER_AUDIO,
                    reply=reply,
                    text=text[:200],
                )
                return GateResult(
                    Outcome.NO_PENDING, "There is no action waiting, so nothing was done."
                )
            return GateResult(Outcome.IGNORED, "")

        log = dict(
            session_id=session_id,
            source=Source.USER_AUDIO,
            action_id=pending.action_id,
            reply=reply,
            text=text[:200],
            fields_hash=pending.fields_hash,
        )

        if pending.state is PendingState.PROPOSED and reply is not Reply.CONFIRM:
            # The read-back has not been spoken yet, so this utterance cannot be a reply to it
            # (for example a late transcription of the request itself). It changes nothing.
            self._log("user_reply", Outcome.IGNORED, **log)
            return self._result(Outcome.IGNORED, "", pending)

        if reply is Reply.CONFIRM:
            if pending.state is not PendingState.READ_BACK:
                self._log("user_reply", Outcome.NOT_READ_BACK, **log)
                return self._result(
                    Outcome.NOT_READ_BACK,
                    "Not committed: the read-back has not been given yet. Read it back first.",
                    pending,
                )
            if needs_number and not knows_number:
                return self._number_refused(pending, number, text)
            return self._commit(pending, Source.USER_AUDIO, utterance=text)

        if needs_number and number and reply is Reply.UNRELATED:
            # Only the number, without the word confirm: ask for both, without using up a try.
            return self._number_refused(pending, None, text)

        if reply is Reply.CANCEL:
            p = self.store.set_state(pending.action_id, PendingState.CANCELLED)
            self._log("user_reply", Outcome.CANCELLED, **log)
            return self._result(
                Outcome.CANCELLED, "Cancelled at the user's request. Nothing was done.", p
            )

        if reply is Reply.HOLD:
            self._log("user_reply", Outcome.HELD, **log)
            return self._result(
                Outcome.HELD, "Holding. Nothing was done. Wait for the user.", pending
            )

        if reply is Reply.AMBIGUOUS:
            if pending.reasks >= self.max_reasks:
                p = self.store.set_state(pending.action_id, PendingState.CANCELLED)
                self._log("user_reply", Outcome.CANCELLED, **log)
                return self._result(
                    Outcome.CANCELLED,
                    "No clear confirmation, so it was cancelled. Nothing was done. The user can "
                    "ask again.",
                    p,
                )
            p = self.store.set_state(pending.action_id, pending.state, reasks=pending.reasks + 1)
            self._log("user_reply", Outcome.REASK, **log)
            return self._result(
                Outcome.REASK,
                "Not committed. Ask once: 'Please say confirm and the number on your screen, or "
                "cancel.'"
                if needs_number
                else "Not committed. Ask once: 'Please say confirm to go ahead, or cancel.'",
                p,
            )

        # NEGATIVE, UNRELATED, EMPTY: never commit. A correction comes back as a new proposal.
        self._log("user_reply", Outcome.NOT_COMMITTED, **log)
        return self._result(
            Outcome.NOT_COMMITTED,
            "Not committed. If the user changed a detail, call propose_action again with the "
            "corrected fields and read the new version back.",
            pending,
        )

    def _number_refused(self, pending: PendingAction, said: str | None, text: str) -> GateResult:
        """A voice confirm without the right number on the screen. Never commits."""
        log = dict(
            session_id=pending.session_id,
            source=Source.USER_AUDIO,
            action_id=pending.action_id,
            text=text[:200],
        )
        press = "Ask the user to press the Confirm button on their screen instead."
        if pending.voice_off:
            self._log("number", Outcome.VOICE_OFF, reason="voice confirm is off", **log)
            return self._result(
                Outcome.VOICE_OFF,
                f"Not committed: voice confirm is off for this action. {press}",
                pending,
            )
        if said is None or len(said) < 2:
            # No number, or noise swallowed half of it: not a wrong guess, so no try is used up.
            self._log(
                "number",
                Outcome.NUMBER_REQUIRED,
                reason="only half a number was heard"
                if said
                else "no number: the speaker may not see this screen",
                **log,
            )
            return self._result(
                Outcome.NUMBER_REQUIRED,
                "Not committed: that had no number. Ask the user to say confirm and the number on "
                "their screen.",
                pending,
            )
        tries = pending.number_tries + 1
        off = tries >= MAX_WRONG_NUMBERS
        p = self.store.set_state(
            pending.action_id,
            pending.state,
            number_tries=tries,
            voice_off=off,
            screen_number=None if off else new_screen_number(pending.screen_number),
        )
        outcome = Outcome.VOICE_OFF if off else Outcome.WRONG_NUMBER
        self._log("number", outcome, reason=f"wrong number, try {tries}", **log)
        return self._result(
            outcome,
            "Not committed: wrong number again, so voice confirm is off for this action and the "
            f"number on their screen is gone. {press}"
            if off
            else "Not committed: that was not the number shown, so there is a new one. Ask "
            "the user to say confirm and the number on their screen.",
            p,
        )

    def on_button_confirm(self, session_id: str, action_id: str, fields_hash_: str) -> GateResult:
        """Accessibility fallback. Same gate, bound to the exact action and fields shown."""
        pending = self._current(session_id)
        log = dict(
            session_id=session_id,
            source=Source.BUTTON,
            action_id=action_id,
            fields_hash=fields_hash_,
        )
        existing = self.store.get_pending(action_id)
        if (
            existing
            and existing.session_id == session_id
            and existing.state is PendingState.COMMITTED
        ):
            return self._commit(existing, Source.BUTTON, utterance=None)
        if not pending:
            existing = self._expire_if_due(existing)
            expired = existing is not None and existing.state is PendingState.EXPIRED
            outcome = Outcome.EXPIRED if expired else Outcome.NO_PENDING
            self._log("button", outcome, **log)
            return GateResult(outcome, "Nothing was done: that action is no longer open.")
        if pending.action_id != action_id or pending.fields_hash != fields_hash_:
            self._log("button", Outcome.STALE_CONFIRM, **log)
            return self._result(
                Outcome.STALE_CONFIRM,
                "Nothing was done: the action changed after it was shown. Check the new details.",
                pending,
            )
        return self._commit(pending, Source.BUTTON, utterance=None)

    def on_button_cancel(self, session_id: str, action_id: str) -> GateResult:
        """The user's own Cancel click. Cancelling is always allowed; it never commits."""
        pending = self._current(session_id)
        if not pending or pending.action_id != action_id:
            return GateResult(Outcome.NO_PENDING, "Nothing to cancel.")
        p = self.store.set_state(action_id, PendingState.CANCELLED)
        self._log(
            "button",
            Outcome.CANCELLED,
            session_id=session_id,
            source=Source.BUTTON,
            action_id=action_id,
        )
        return self._result(Outcome.CANCELLED, "Cancelled with the on-screen button.", p)

    # ------------------------------------------------------------------ commit

    def _commit(self, pending: PendingAction, source: Source, utterance: str | None) -> GateResult:
        log = dict(
            session_id=pending.session_id,
            source=source,
            action_id=pending.action_id,
            kind=pending.kind,
            fields_hash=pending.fields_hash,
            tier=pending.tier,
        )
        if pending.state is PendingState.COMMITTED:
            self._log("commit", Outcome.ALREADY_COMMITTED, reference=pending.reference, **log)
            return self._result(
                Outcome.ALREADY_COMMITTED,
                f"Already done, reference {pending.reference}.",
                pending,
                reference=pending.reference,
            )

        # Re-validate from the stored copy: the hash must still match the fields we stored.
        fields = FIELD_MODELS[pending.kind].model_validate(pending.fields)
        if fields_hash(pending.kind, fields) != pending.fields_hash:
            self._log("commit", Outcome.STALE_CONFIRM, **log)
            return self._result(Outcome.STALE_CONFIRM, "Nothing was done: fields changed.", pending)
        tier = self.tier_rule(pending.kind, fields, self.get_employee(pending.employee_id))
        if tier is Tier.HIGH and pending.kind is not ActionKind.REQUEST_APPROVAL:
            self._log("commit", Outcome.NEEDS_APPROVER, **log)
            return self._result(
                Outcome.NEEDS_APPROVER, "Nothing was done: this needs an approver.", pending
            )

        is_request = pending.kind is ActionKind.REQUEST_APPROVAL
        now = self.clock()

        def make_record(reference: str) -> dict[str, Any]:
            return {
                "reference": reference,
                "kind": str(pending.kind),
                "fields": dict(pending.fields),
                "fields_hash": pending.fields_hash,
                "employee_id": pending.employee_id,
                "session_id": pending.session_id,
                "action_id": pending.action_id,
                "tier": str(pending.tier),
                "status": "awaiting_approver" if is_request else "logged",
                "confirmed_by": str(source),
                "confirm_utterance": utterance,
                "committed_at": now,
            }

        reference, created = self.store.commit_once(pending.action_id, make_record)
        outcome = Outcome.SUBMITTED_FOR_APPROVAL if is_request else Outcome.COMMITTED
        if not created:
            outcome = Outcome.ALREADY_COMMITTED
        fresh = {k: v for k, v in self._just_done.items() if now - v[0] < JUST_DONE_SECONDS}
        self._just_done = fresh
        self._just_done[self._what(pending.session_id, pending.kind, pending.fields)] = (
            now,
            reference,
        )
        self._log("commit", outcome, reference=reference, utterance=utterance, **log)
        committed = self.store.get_pending(pending.action_id)
        message = (
            f"Sent to the approver. Reference {reference}. It is not approved yet; the approver "
            "decides on the approver page."
            if is_request
            else f"Done. Reference {reference}."
        )
        return self._result(outcome, message, committed, reference=reference)

    # ------------------------------------------------------------------ approver

    def approver_decide(self, reference: str, approver_id: str, approve: bool) -> GateResult:
        record = self.store.get_record(reference)
        session = record["session_id"] if record else ""
        if not record or record["kind"] != str(ActionKind.REQUEST_APPROVAL):
            self._log(
                "approver",
                Outcome.NO_PENDING,
                session_id=session,
                source=Source.APPROVER,
                reference=reference,
                approver_id=approver_id,
            )
            return GateResult(Outcome.NO_PENDING, "No such approval request.")
        if record["fields"]["approver_id"] != approver_id:
            self._log(
                "approver",
                Outcome.FORBIDDEN,
                session_id=session,
                source=Source.APPROVER,
                reference=reference,
                approver_id=approver_id,
            )
            return GateResult(Outcome.FORBIDDEN, "Only the named approver can decide this.")
        if record.get("employee_id") == approver_id:
            # PRC-2.6: nobody may approve a purchase they requested, whatever the token says.
            self._log(
                "approver",
                Outcome.FORBIDDEN,
                session_id=session,
                source=Source.APPROVER,
                reference=reference,
                approver_id=approver_id,
                reason="requester cannot approve their own request",
            )
            return GateResult(
                Outcome.FORBIDDEN,
                "Nobody may approve their own request (clause PRC-2.6).",
                card="Nobody can approve their own request (clause PRC-2.6).",
            )
        if record["status"] != "awaiting_approver":
            return GateResult(
                Outcome.ALREADY_COMMITTED,
                f"Already {record['status']}.",
                card=f"Already {record['status']}.",
                reference=reference,
            )
        status = "approved" if approve else "rejected"
        self.store.update_record(
            reference, status=status, decided_by=approver_id, decided_at=self.clock()
        )
        outcome = Outcome.APPROVED if approve else Outcome.REJECTED
        self._log(
            "approver",
            outcome,
            session_id=session,
            source=Source.APPROVER,
            reference=reference,
            approver_id=approver_id,
        )
        return GateResult(outcome, f"Request {reference} {status}.", reference=reference)
