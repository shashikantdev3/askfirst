"""What people read on the page: never the model's instructions, a tool name or an employee id.
And what they hear: a short read-back, with everything else on the card."""

import re

import pytest

from app.agents.summariser import TemplateSummariser, about_the_rule
from app.gate.actions import (
    NUMBER_ENDING,
    ActionKind,
    ApprovalRequestFields,
    SpendExceptionFields,
    speech_text,
)
from app.gate.gate import GateResult, Outcome
from app.live.fake import RuleBrain
from app.policy.directory import load_directory
from tests.test_live_session import EXCEPTION, Harness, run
from tests.test_screen_number import propose, wrong
from tests.test_workspaces_and_security import A, B, bearer, log_one, make_client, recv_until

LEAK = re.compile(
    r"\b(request_approval|propose_action|log_spend_exception|file_compliance_ticket|search_policy"
    r"|get_employee|call|the user|offer to|explain why|word for word)\b|\bE\d{3}\b|_",
    re.I,
)


@pytest.mark.parametrize("outcome", list(Outcome))
def test_every_outcome_has_a_plain_text(outcome):
    text = GateResult(
        outcome, "Ask the user to call propose_action (id E201)", reference="X"
    ).user_text
    assert not LEAK.search(text), text
    assert text or outcome in (Outcome.IGNORED, Outcome.HELD, Outcome.PROPOSED)


def test_real_refusals_have_plain_texts(gate):
    seen = {}
    p = propose(gate)
    for said in ("confirm", f"confirm {wrong(p.screen_number)}", "confirm 23 45", "yes", "hmm ok"):
        r = gate.on_user_transcript("S1", said)
        seen[r.outcome] = r.user_text
    seen[Outcome.STALE_CONFIRM] = gate.on_button_confirm("S1", p.action_id, "x" * 64).user_text
    bad = gate.propose("S1", "E101", "log_spend_exception", {"vendor": "X"})
    own = gate.propose(
        "S1", "E101", "request_approval",
        {"approver_id": "E101", "subject": "x", "summary": "x", "clause_id": "PRC-5.1"},
    )  # fmt: skip
    for text in (*seen.values(), bad.user_text, own.user_text):
        assert text and not LEAK.search(text), text
    assert "PRC-2.6" in own.user_text


def needs_approver_event(text):
    async def scenario():
        async with Harness(RuleBrain()) as h:
            h.gate.escalation_note = h.directory.escalation_note
            await h.say(text)
            return [e for e in h.of("gate") if e["outcome"] == "needs_approver"][-1]

    return run(scenario())


def test_the_needs_an_approver_card_is_written_for_the_user():
    ev = needs_approver_event(EXCEPTION.replace("2.3 lakh", "4.2 lakh"))
    assert ev["message"] == (
        "It is above the exception ceiling of Rs 2,50,000 (clause PRC-5.1). Nothing was saved. "
        "Ravi Menon, Director, can approve it."
    )


def test_prc_4_4_card_and_approver_page_give_the_real_reason():
    client, rt = make_client()
    log_one(client, A)  # the second exception this quarter
    with client.websocket_connect("/ws") as ws:
        ws.send_json({"type": "start", "employee_id": "E101", "workspace": A})
        recv_until(ws, lambda e: e["type"] == "ready")
        text = "/say Log a spend exception for 2.2 lakh with Kaveri Castings."
        ws.send_json({"type": "text", "text": text})
        ev, _ = recv_until(ws, lambda e: e.get("outcome") == "needs_approver")
        assert ev["message"] == (
            "Both spend exceptions this quarter are used (clause PRC-4.4). Nothing was saved. "
            "Ravi Menon, Director, can approve it."
        )
        ws.send_json({"type": "text", "text": "/say Yes, send it"})
        recv_until(ws, lambda e: e.get("pending", {}).get("voice_ready"))
        ws.send_json({"type": "text", "text": "/say confirm"})
        recv_until(ws, lambda e: e.get("outcome") == "submitted_for_approval")
    h = {"X-Workspace": A}
    t = client.post("/api/approver/token", json={"approver_id": "E201"}, headers=h).json()["token"]
    row = client.get("/api/approvals", headers=h | bearer(t)).json()["approvals"][0]
    assert row["reason"] == "Both spend exceptions this quarter are used (clause PRC-4.4)."
    assert "limit" not in row["summary"].lower() and "2,00,000" not in row["summary"]
    assert "ceiling" in row["fields"]["summary"] and row["details"] == ""  # the model's own claim
    assert rt.workspaces.get(B).store.get_record("AR-0021") is None


@pytest.mark.parametrize(
    "text, bad",
    [
        ("The amount exceeds their INR 200,000 limit.", True),
        ("They have already used one exception this quarter.", True),
        ("Clause PRC-4.4 sends this to you.", True),
        ("This constitutes an exceptions already used risk flag.", True),
        ("Shashikant Dev asks for Rs 2,20,000 for a new mould from Kaveri Castings.", False),
    ],
)
def test_a_summary_that_explains_the_rule_is_not_used(text, bad):
    """The server writes the reason. A model's version of it once told the approver a wrong one."""
    assert about_the_rule(text) is bad


def test_reason_for_a_request_below_every_limit_does_not_invent_one():
    d = load_directory()
    fields = {"amount_inr": 150_000, "clause_id": "PRC-5.1", "subject": "x", "summary": "x"}
    assert "above" not in d.reason_for("E101", fields)
    assert d.reason_for("E101", {**fields, "amount_inr": 240_000}) == (
        "It is above the requester's own limit of Rs 2,00,000 (clause PRC-5.1)."
    )


def test_template_summary_leaves_the_reason_to_the_server():
    case = {"request": {"subject": "New mould", "amount_inr": 220_000, "summary": "A mould failed"},
            "requester": {"name": "Shashikant Dev"}, "vendor": None}  # fmt: skip
    text = run(TemplateSummariser().summarise(case))
    assert "Shashikant Dev" in text and not about_the_rule(text)


# ------------------------------------------------------------------ what is said aloud

LONG = {
    "vendor": "Deccan Hydraulics",
    "amount_inr": 230_000,
    "category": "hydraulic spares",
    "justification": "The hydraulic pump on press line 2 failed, causing a production line stoppage"
    " since this morning; the order must go out today.",
    "clause_id": "PRC-4.2",
}


def said(language="en", changed_from=None, number=True, **changes):
    fields = SpendExceptionFields(**{**LONG, **changes})
    kw = {"ending": NUMBER_ENDING} if number else {}
    return speech_text(
        ActionKind.LOG_SPEND_EXCEPTION, fields, language=language, changed_from=changed_from, **kw
    )


def test_the_spoken_read_back_is_short_and_has_the_key_facts():
    assert said() == (
        "Spend exception: two lakh thirty thousand rupees, Deccan Hydraulics. Reason: The "
        "hydraulic pump on press line 2 failed. Clause PRC-4.2. "
        "Say confirm and the number on your screen."
    )
    hindi = said("hi")
    assert "दो लाख तीस हज़ार रुपये, Deccan Hydraulics" in hindi and "PRC-4.2" in hindi
    for text in (said(), hindi, said(number=False)):
        assert len(text.split()) <= 34  # about 8 seconds


def test_after_a_correction_only_the_change_is_said():
    assert said(changed_from=LONG, amount_inr=240_000) == (
        "Changed to two lakh forty thousand rupees, Deccan Hydraulics. "
        "Say confirm and the number on your screen."
    )
    assert "दो लाख चालीस हज़ार रुपये, Deccan Hydraulics" in said("hi", LONG, amount_inr=240_000)
    other = said(changed_from=LONG, justification="Safety guards are missing")
    assert "Reason: Safety guards are missing" in other  # a new reason is said as well


def test_spoken_approval_request_is_short():
    fields = ApprovalRequestFields(
        approver_id="E201", subject="Approval request for Kaveri Castings mould",
        summary="A mould failed.", amount_inr=220_000, clause_id="PRC-4.4",
    )  # fmt: skip
    text = speech_text(
        ActionKind.REQUEST_APPROVAL,
        fields,
        people={"E201": "Ravi Menon, Director, Operations Pune"},
    )
    assert text == (
        "Approval request to Ravi Menon, Director: Kaveri Castings mould, two lakh twenty thousand "
        "rupees. Clause PRC-4.4. Say confirm, or tell me what to change."
    )


def test_done_is_one_short_line_in_the_users_language():
    async def scenario(first, want):
        async with Harness(RuleBrain()) as h:
            sent = []
            real = h.link.send_text

            async def spy(text):
                sent.append(text)
                await real(text)

            h.link.send_text = spy
            await h.say(first)
            await h.say("Confirm.")  # one word says nothing about the language
            assert any(want in t for t in sent)

    run(scenario(EXCEPTION, 'Say only: "Done. Reference SE-0001."'))
    run(
        scenario(
            "Line band hai. Deccan Hydraulics ka 2.3 lakh ka spend exception log kar do.",
            'Say only: "Ho gaya. Reference SE-0001."',
        )
    )
