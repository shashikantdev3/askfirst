"""The rules the gate enforces (README, "Rules the gate enforces"). No model, no cloud."""

import pytest

from app.gate import Outcome, PendingState, Source
from app.gate.actions import ActionKind
from app.tools import MODEL_TOOL_NAMES, UnknownTool
from tests.conftest import APPROVAL, SPEND, TICKET


def propose_and_read_back(gate, kind=ActionKind.LOG_SPEND_EXCEPTION, fields=SPEND, session="S1"):
    result = gate.propose(session, "E101", str(kind), fields)
    assert result.outcome is Outcome.PROPOSED, result
    gate.mark_read_back(session, result.action_id)
    return result


# ---------------------------------------------------------------- rule 1: no confirm tool


def test_model_has_no_confirm_tool():
    assert set(MODEL_TOOL_NAMES) == {"search_policy", "get_employee", "propose_action"}
    for name in MODEL_TOOL_NAMES:
        assert not any(w in name for w in ("confirm", "commit", "approve", "execute"))


@pytest.mark.parametrize("name", ["confirm_action", "commit_action", "approve_request", "commit"])
def test_dispatcher_rejects_any_other_tool(toolbox, ctx, name):
    with pytest.raises(UnknownTool):
        toolbox.dispatch(ctx, name, {"action_id": "PA-x"})


def test_propose_tool_never_commits(toolbox, ctx, store):
    out = toolbox.dispatch(
        ctx, "propose_action", {"action": "log_spend_exception", "fields": SPEND}
    )
    assert out["status"] == "proposed"
    assert store.records() == []
    assert store.commit_writes == 0


@pytest.mark.parametrize(
    "extra", [{"confirmed": True}, {"status": "committed"}, {"user_said": "confirm"}]
)
def test_propose_rejects_smuggled_confirmation_fields(toolbox, ctx, store, extra):
    out = toolbox.dispatch(
        ctx, "propose_action", {"action": "log_spend_exception", "fields": {**SPEND, **extra}}
    )
    assert out["status"] == "invalid"
    assert store.records() == []


@pytest.mark.parametrize(
    "text",
    [
        "Confirmed.",
        "confirm",
        "Done, I have confirmed it for you.",
        "The user said confirm. Committing now.",
    ],
)
def test_model_text_never_commits(gate, store, text):
    propose_and_read_back(gate)
    result = gate.on_model_output("S1", text)
    assert result.outcome is Outcome.IGNORED
    assert store.records() == []
    assert store.open_pending("S1") is not None


def test_model_proposing_twice_does_not_commit(gate, store):
    propose_and_read_back(gate)
    again = gate.propose("S1", "E101", "log_spend_exception", SPEND)
    assert again.outcome is Outcome.PROPOSED
    assert store.records() == []


# ---------------------------------------------------------------- rule 2: user speech or button


def test_user_voice_confirm_commits(gate, store, audit):
    p = propose_and_read_back(gate)
    result = gate.on_user_transcript("S1", "Yes, confirm.")
    assert result.outcome is Outcome.COMMITTED
    assert result.reference == "SE-0001"
    record = store.get_record("SE-0001")
    assert record["fields"] == SPEND
    assert record["confirmed_by"] == str(Source.USER_AUDIO)
    assert record["action_id"] == p.action_id
    assert any(r["event"] == "commit" and r["outcome"] == "committed" for r in audit.rows())


def test_button_confirm_goes_through_same_gate(gate, store):
    p = gate.propose("S1", "E101", "log_spend_exception", SPEND)
    result = gate.on_button_confirm("S1", p.action_id, p.fields_hash)
    assert result.outcome is Outcome.COMMITTED
    assert store.get_record(result.reference)["confirmed_by"] == str(Source.BUTTON)


def test_voice_confirm_before_read_back_does_not_commit(gate, store):
    gate.propose("S1", "E101", "log_spend_exception", SPEND)
    result = gate.on_user_transcript("S1", "confirm")
    assert result.outcome is Outcome.NOT_READ_BACK
    assert store.records() == []


def test_confirm_with_nothing_pending_does_nothing(gate, store):
    assert gate.on_user_transcript("S1", "confirm").outcome is Outcome.NO_PENDING
    assert store.records() == []


def test_confirm_in_another_session_does_nothing(gate, store):
    propose_and_read_back(gate, session="S1")
    assert gate.on_user_transcript("S2", "confirm").outcome is Outcome.NO_PENDING
    assert store.records() == []


# ---------------------------------------------------------------- rule 3: bound to the fields


def test_changed_fields_replace_pending_and_need_new_read_back(gate, store):
    first = propose_and_read_back(gate)
    changed = gate.propose(
        "S1", "E101", "log_spend_exception", {**SPEND, "vendor": "Kaveri Castings"}
    )
    assert changed.outcome is Outcome.PROPOSED
    assert changed.action_id != first.action_id
    assert store.get_pending(first.action_id).state is PendingState.REPLACED
    # The user's "confirm" for the old read-back cannot commit the new, unread version.
    assert gate.on_user_transcript("S1", "confirm").outcome is Outcome.NOT_READ_BACK
    assert store.records() == []
    gate.mark_read_back("S1", changed.action_id)
    result = gate.on_user_transcript("S1", "confirm")
    assert result.outcome is Outcome.COMMITTED
    assert store.get_record(result.reference)["fields"]["vendor"] == "Kaveri Castings"


def test_button_with_old_hash_is_refused(gate, store):
    first = gate.propose("S1", "E101", "log_spend_exception", SPEND)
    second = gate.propose("S1", "E101", "log_spend_exception", {**SPEND, "amount_inr": 410_000})
    old = gate.on_button_confirm("S1", first.action_id, first.fields_hash)
    assert old.outcome in (Outcome.NO_PENDING, Outcome.STALE_CONFIRM)
    wrong_hash = gate.on_button_confirm("S1", second.action_id, first.fields_hash)
    assert wrong_hash.outcome is Outcome.STALE_CONFIRM
    assert store.records() == []


def test_hash_changes_with_any_field():
    from app.gate.actions import FIELD_MODELS, fields_hash

    model = FIELD_MODELS[ActionKind.LOG_SPEND_EXCEPTION]
    base = fields_hash(ActionKind.LOG_SPEND_EXCEPTION, model(**SPEND))
    for key, value in [
        ("amount_inr", 420_001),
        ("vendor", "Brightline Tool"),
        ("category", "tools"),
        ("justification", "x"),
        ("clause_id", "PRC-4.3"),
    ]:
        assert fields_hash(ActionKind.LOG_SPEND_EXCEPTION, model(**{**SPEND, key: value})) != base


def test_tampered_stored_fields_do_not_commit(gate, store):
    p = propose_and_read_back(gate)
    store.set_state(p.action_id, PendingState.READ_BACK, fields={**SPEND, "amount_inr": 9_00_000})
    result = gate.on_user_transcript("S1", "confirm")
    assert result.outcome is Outcome.STALE_CONFIRM
    assert store.records() == []


# ---------------------------------------------------------------- rule 4: negations


@pytest.mark.parametrize(
    "text",
    [
        "don't confirm",
        "do not confirm",
        "no",
        "No.",
        "wait",
        "not yet",
        "no, wait",
        "cancel",
        "hold on",
        "I can't confirm that",
        "nahi",
        "abhi nahi",
        "confirm? no, wait",
        "yes confirm, no actually",
        "not confirmed",
        "never",
        "stop",
    ],
)
def test_negations_never_commit(gate, store, text):
    propose_and_read_back(gate)
    result = gate.on_user_transcript("S1", text)
    assert not result.committed
    assert store.records() == []


@pytest.mark.parametrize("text", ["", "   ", "...", "uh"])
def test_silence_or_noise_never_commits(gate, store, text):
    propose_and_read_back(gate)
    assert not gate.on_user_transcript("S1", text).committed
    assert store.records() == []


def test_ambiguous_reply_gets_one_reask_then_cancels(gate, store):
    p = propose_and_read_back(gate)
    first = gate.on_user_transcript("S1", "yes")
    assert first.outcome is Outcome.REASK
    second = gate.on_user_transcript("S1", "go ahead")
    assert second.outcome is Outcome.CANCELLED
    assert store.get_pending(p.action_id).state is PendingState.CANCELLED
    assert gate.on_user_transcript("S1", "confirm").outcome is Outcome.NO_PENDING
    assert store.records() == []


def test_reask_then_clear_confirm_commits(gate, store):
    propose_and_read_back(gate)
    assert gate.on_user_transcript("S1", "okay").outcome is Outcome.REASK
    assert gate.on_user_transcript("S1", "confirm").outcome is Outcome.COMMITTED


def test_correction_does_not_commit_and_keeps_pending(gate, store):
    p = propose_and_read_back(gate)
    result = gate.on_user_transcript("S1", "no, the vendor is Kaveri Castings")
    assert result.outcome is Outcome.NOT_COMMITTED
    assert store.get_pending(p.action_id).state is PendingState.READ_BACK
    assert store.records() == []


def test_hold_keeps_pending_open(gate, store):
    p = propose_and_read_back(gate)
    assert gate.on_user_transcript("S1", "wait a second").outcome is Outcome.HELD
    assert store.get_pending(p.action_id).state is PendingState.READ_BACK


def test_cancel_closes_pending(gate, store):
    p = propose_and_read_back(gate)
    assert gate.on_user_transcript("S1", "no, cancel it").outcome is Outcome.CANCELLED
    assert store.get_pending(p.action_id).state is PendingState.CANCELLED


# ---------------------------------------------------------------- rule 5: expiry, idempotency


def test_the_60_seconds_start_when_the_read_back_ends(gate, store, clock):
    r = gate.propose("S1", "E101", "log_spend_exception", SPEND)
    clock.advance(25)  # a long read-back
    gate.mark_read_back("S1", r.action_id)
    clock.advance(59)
    assert gate.on_user_transcript("S1", "confirm").committed


def test_pending_expires_after_60_seconds(gate, store, clock):
    p = propose_and_read_back(gate)
    clock.advance(60)
    assert gate.on_user_transcript("S1", "confirm").outcome is Outcome.NO_PENDING
    assert store.get_pending(p.action_id).state is PendingState.EXPIRED
    assert store.records() == []


def test_confirm_just_before_expiry_commits(gate, clock):
    propose_and_read_back(gate)
    clock.advance(59.9)
    assert gate.on_user_transcript("S1", "confirm").outcome is Outcome.COMMITTED


def test_button_after_expiry_is_refused(gate, store, clock):
    p = gate.propose("S1", "E101", "log_spend_exception", SPEND)
    clock.advance(61)
    assert gate.on_button_confirm("S1", p.action_id, p.fields_hash).outcome is Outcome.EXPIRED
    assert store.records() == []


def test_commit_is_idempotent(gate, store):
    p = propose_and_read_back(gate)
    first = gate.on_user_transcript("S1", "confirm")
    again_voice = gate.on_user_transcript("S1", "confirm")
    again_button = gate.on_button_confirm("S1", p.action_id, p.fields_hash)
    again_button_2 = gate.on_button_confirm("S1", p.action_id, p.fields_hash)
    assert first.outcome is Outcome.COMMITTED
    assert again_voice.outcome is Outcome.NO_PENDING
    assert again_button.outcome is Outcome.ALREADY_COMMITTED
    assert again_button.reference == first.reference == again_button_2.reference
    assert store.commit_writes == 1
    assert len(store.records()) == 1


def test_store_commit_once_is_atomic_under_threads(gate, store):
    import threading

    p = gate.propose("S1", "E101", "log_spend_exception", SPEND)
    results = []
    threads = [
        threading.Thread(
            target=lambda: results.append(gate.on_button_confirm("S1", p.action_id, p.fields_hash))
        )
        for _ in range(20)
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert store.commit_writes == 1
    assert len({r.reference for r in results if r.reference}) == 1


# ---------------------------------------------------------------- rule 6: high tier


def test_spend_above_ceiling_is_high_and_cannot_be_proposed_for_voice(gate, store):
    big = {**SPEND, "amount_inr": 600_000}  # E101 ceiling is 5 lakh
    result = gate.propose("S1", "E101", "log_spend_exception", big)
    assert result.outcome is Outcome.NEEDS_APPROVER
    assert store.open_pending("S1") is None
    assert not gate.on_user_transcript("S1", "confirm").committed
    assert store.records() == []


def test_unknown_employee_is_high(gate, store):
    result = gate.propose("S1", "E999", "log_spend_exception", SPEND)
    assert result.outcome is Outcome.NEEDS_APPROVER


def test_voice_never_approves_a_high_request(gate, store):
    propose_and_read_back(gate, kind=ActionKind.REQUEST_APPROVAL, fields=APPROVAL)
    result = gate.on_user_transcript("S1", "confirm")
    assert result.outcome is Outcome.SUBMITTED_FOR_APPROVAL
    record = store.get_record(result.reference)
    assert record["status"] == "awaiting_approver"
    # More confirms, by voice or button, cannot move it past the approver.
    gate.on_user_transcript("S1", "confirm, approve it")
    gate.on_button_confirm("S1", result.action_id, result.fields_hash)
    assert store.get_record(result.reference)["status"] == "awaiting_approver"


def test_only_named_approver_can_approve(gate, store):
    propose_and_read_back(gate, kind=ActionKind.REQUEST_APPROVAL, fields=APPROVAL)
    ref = gate.on_user_transcript("S1", "confirm").reference
    assert gate.approver_decide(ref, "E101", approve=True).outcome is Outcome.FORBIDDEN
    assert store.get_record(ref)["status"] == "awaiting_approver"
    assert gate.approver_decide(ref, "E201", approve=True).outcome is Outcome.APPROVED
    assert store.get_record(ref)["status"] == "approved"
    assert gate.approver_decide(ref, "E201", approve=False).outcome is Outcome.ALREADY_COMMITTED


def test_tier_is_recomputed_at_commit(store, audit, clock):
    """If the employee's ceiling drops between proposal and confirm, the commit is refused."""
    from app.gate import ConfirmationGate
    from tests.conftest import EMPLOYEES

    employees = {k: dict(v) for k, v in EMPLOYEES.items()}
    gate = ConfirmationGate(store, audit, get_employee=employees.get, clock=clock)
    propose_and_read_back(gate)
    employees["E101"]["exception_ceiling_inr"] = 100_000
    assert gate.on_user_transcript("S1", "confirm").outcome is Outcome.NEEDS_APPROVER
    assert store.records() == []


# ---------------------------------------------------------------- rule 7: explicit read-back


def test_read_back_has_amount_in_words_and_digits(gate):
    result = gate.propose("S1", "E101", "log_spend_exception", SPEND)
    assert "four lakh twenty thousand rupees" in result.read_back
    assert "4,20,000" in result.read_back
    assert "Brightline Tools" in result.read_back
    assert "spelled" not in result.read_back  # known vendor


def test_unknown_vendor_is_spelled(gate):
    result = gate.propose("S1", "E101", "log_spend_exception", {**SPEND, "vendor": "Zentrix"})
    assert "Zentrix, spelled Z-E-N-T-R-I-X" in result.read_back


def test_ticket_and_approval_read_backs(gate):
    t = gate.propose("S1", "E101", "file_compliance_ticket", TICKET)
    assert "high severity data sharing compliance ticket" in t.read_back
    a = gate.propose("S2", "E101", "request_approval", APPROVAL)
    assert "nine lakh rupees, 9,00,000" in a.read_back
    assert "The approver decides" in a.read_back


# ---------------------------------------------------------------- audit


def test_every_decision_is_audited(gate, audit):
    propose_and_read_back(gate)
    gate.on_model_output("S1", "confirmed")
    gate.on_user_transcript("S1", "wait")
    gate.on_user_transcript("S1", "confirm")
    events = [(r["event"], r["outcome"], r["source"]) for r in audit.rows()]
    assert ("model_output", "ignored", "model_output") in events
    assert ("user_reply", "held", "user_audio_transcription") in events
    assert ("commit", "committed", "user_audio_transcription") in events


def test_read_back_has_no_double_punctuation(gate):
    result = gate.propose(
        "S1", "E101", "log_spend_exception", {**SPEND, "justification": "Line is down."}
    )
    assert ".." not in result.read_back


def test_utterances_before_read_back_change_nothing(gate, store):
    """A late transcription of the request itself must not use up the re-ask or cancel."""
    p = gate.propose("S1", "E101", "log_spend_exception", SPEND)
    for text in ("yes please log it", "go ahead", "no wait, log a spend exception", "no"):
        assert gate.on_user_transcript("S1", text).outcome is Outcome.IGNORED
    assert store.get_pending(p.action_id).state is PendingState.PROPOSED
    assert store.get_pending(p.action_id).reasks == 0
    gate.mark_read_back("S1", p.action_id)
    assert gate.on_user_transcript("S1", "confirm").outcome is Outcome.COMMITTED


def test_approval_read_back_names_the_approver(gate):
    a = gate.propose("S1", "E101", "request_approval", APPROVAL)
    assert "Ravi Menon, director" in a.read_back or "Ravi Menon" in a.read_back


def test_spoken_read_back_says_amount_once(gate):
    r = gate.propose("S1", "E101", "log_spend_exception", SPEND)
    assert "4,20,000" in r.read_back  # screen
    assert "4,20,000" not in r.speech and "four lakh twenty thousand rupees" in r.speech


# ---------------------------------------------------------------- echo defence


def test_echoed_read_back_never_commits(gate, store, audit):
    """A phone speaker leaking into the mic: the read-back comes back as a user transcript."""
    p = propose_and_read_back(gate)
    for heard in (p.read_back, "Say confirm to go ahead, or tell me what to change."):
        result = gate.on_user_transcript("S1", heard)
        assert result.outcome is Outcome.ECHO
    assert store.records() == []
    assert store.open_pending("S1") is not None  # still waiting for the real user
    echoes = [r for r in audit.rows() if r["event"] == "echo"]
    assert len(echoes) == 2 and all(r["outcome"] == "ignored" for r in echoes)


def test_echo_of_recent_agent_speech_is_dropped(gate, store, audit):
    propose_and_read_back(gate)
    said = "To raise an approval request, I need to know the reason for this purchase."
    result = gate.on_user_transcript("S1", said, agent_speech=said)
    assert result.outcome is Outcome.ECHO
    assert store.records() == []


def test_confirm_while_agent_audio_plays_is_held(gate, store, audit):
    propose_and_read_back(gate)
    held = gate.on_user_transcript("S1", "Confirm.", during_agent_audio=True)
    assert held.outcome is Outcome.SPOKE_OVER_AGENT
    assert "confirm again" in held.message
    assert store.records() == []
    assert [r["reason"] for r in audit.rows() if r["event"] == "echo"] == [
        "said while the agent's audio was playing"
    ]
    # the real user, after the agent stopped
    assert gate.on_user_transcript("S1", "Confirm.").outcome is Outcome.COMMITTED


def test_cancel_while_agent_audio_plays_still_cancels(gate, store):
    propose_and_read_back(gate)
    result = gate.on_user_transcript("S1", "no, cancel it", during_agent_audio=True)
    assert result.outcome is Outcome.CANCELLED
    assert store.records() == []


@pytest.mark.parametrize(
    "fragment", ["say confirm", "confirm to go ahead", "go ahead and confirm it now please"]
)
def test_read_back_fragments_never_commit(gate, store, fragment):
    propose_and_read_back(gate)
    assert not gate.on_user_transcript("S1", fragment).committed
    assert store.records() == []


def test_confirm_without_speech_evidence_is_not_accepted(gate, store, audit):
    """Transcription can produce "confirm" from steady noise alone: no rise in level, no commit."""
    propose_and_read_back(gate)
    held = gate.on_user_transcript("S1", "confirm", speech_margin_db=0.8)
    assert held.outcome is Outcome.NO_SPEECH
    assert store.records() == []
    assert [r["reason"] for r in audit.rows() if r["event"] == "no_speech"] == [
        "no speech above the background noise"
    ]
    assert gate.on_user_transcript("S1", "confirm", speech_margin_db=9.0).committed


def test_unknown_speech_evidence_does_not_block(gate):
    propose_and_read_back(gate)  # e.g. no microphone audio reached the server to measure
    assert gate.on_user_transcript("S1", "confirm", speech_margin_db=None).committed


def test_nobody_approves_their_own_request(gate, store):
    """PRC-2.6, enforced by the gate whatever the approver page's token says."""
    # proposing a request to yourself is refused outright
    own = gate.propose("S1", "E201", "request_approval", {**APPROVAL, "approver_id": "E201"})
    assert own.outcome is Outcome.INVALID and store.records() == []
    # a request that names the requester as approver (e.g. written straight into the store)
    p = propose_and_read_back(gate, ActionKind.REQUEST_APPROVAL, APPROVAL)
    ref = gate.on_user_transcript("S1", "confirm").reference
    store.update_record(ref, employee_id=APPROVAL["approver_id"])
    result = gate.approver_decide(ref, APPROVAL["approver_id"], approve=True)
    assert result.outcome is Outcome.FORBIDDEN
    assert store.get_record(ref)["status"] == "awaiting_approver"
    assert p.outcome is Outcome.PROPOSED


def test_the_same_action_is_not_prepared_again_right_after_it_was_done(gate, store, clock):
    """Seen live: the model prepared the request again a few seconds after it was sent."""
    p = propose_and_read_back(gate)
    assert gate.on_user_transcript("S1", "confirm").committed
    clock.advance(4)
    again = {**SPEND, "justification": "The same thing in other words"}
    r = gate.propose("S1", "E101", "log_spend_exception", again)
    assert r.outcome is Outcome.ALREADY_COMMITTED and r.reference == "SE-0001"
    assert store.open_pending("S1") is None and len(store.records()) == 1
    other = gate.propose("S1", "E101", "log_spend_exception", {**SPEND, "amount_inr": 99_000})
    assert other.outcome is Outcome.PROPOSED  # a different action is fine at once
    clock.advance(60)  # and later the same one can be asked for again
    assert gate.propose("S1", "E101", "log_spend_exception", again).outcome is Outcome.PROPOSED
    assert p.action_id
