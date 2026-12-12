"""The live session with a scripted fake model: the action flow end to end, no network."""

import asyncio

import pytest

from app.gate import ConfirmationGate, MemoryAudit, MemoryStore
from app.live.fake import FakeLink, RuleBrain, SelfConfirmingBrain, parse_amount
from app.live.link import AgentAudio
from app.live.session import LiveSession, clause_ids_in
from app.policy.directory import load_directory
from app.policy.search import LexicalIndex


class Harness:
    def __init__(self, brain, employee_id="E101"):
        self.directory = load_directory()
        self.store, self.audit = MemoryStore(), MemoryAudit()
        self.gate = ConfirmationGate(
            self.store,
            self.audit,
            get_employee=self.directory.employee,
            tier_rule=self.directory.tier_rule,
            known_names=self.directory.is_known_vendor,
        )
        self.events, self.audio, self.brain = [], [], brain
        self.link: FakeLink | None = None
        self.employee_id = employee_id

    async def factory(self, spec):
        self.link = FakeLink(spec, self.brain)
        return self.link

    async def __aenter__(self):
        async def emit(e):
            self.events.append(e)

        async def emit_audio(b):
            self.audio.append(b)

        self.session = LiveSession(
            session_id="S1",
            employee_id=self.employee_id,
            gate=self.gate,
            directory=self.directory,
            index=LexicalIndex(),
            link_factory=self.factory,
            emit=emit,
            emit_audio=emit_audio,
        )
        await self.session.start()
        self.task = asyncio.create_task(self.session.run())
        return self

    async def __aexit__(self, *exc):
        await self.session.close()
        await asyncio.wait_for(self.task, 2)

    async def settle(self):
        for _ in range(200):
            await asyncio.sleep(0)
            if self.link.queue.empty():
                for _ in range(20):
                    await asyncio.sleep(0)
                if self.link.queue.empty():
                    return

    async def say(self, text):
        await self.link.user_says(text)
        await self.settle()

    async def type(self, text):
        await self.session.client_message({"type": "text", "text": text})
        await self.settle()

    def of(self, kind):
        return [e for e in self.events if e["type"] == kind]

    def last_pending(self):
        return [e["pending"] for e in self.events if e.get("pending")][-1]

    def gate_outcomes(self):
        return [e["outcome"] for e in self.of("gate")]


def run(coro):
    return asyncio.run(coro)


EXCEPTION = "Press line 2 is down. Log a spend exception for 2.3 lakh with Deccan Hydraulics."


def test_voice_action_end_to_end():
    async def scenario():
        async with Harness(RuleBrain()) as h:
            await h.say(EXCEPTION)
            card = h.last_pending()
            assert card["kind"] == "log_spend_exception"
            assert card["fields"]["amount_inr"] == 230000
            assert card["voice_ready"]  # turn ended after the read-back was spoken
            assert h.store.records() == []
            await h.say("Yes, confirm.")
            assert "committed" in h.gate_outcomes()
            [record] = h.store.records()
            assert record["reference"] == "SE-0001"
            assert record["confirmed_by"] == "user_audio_transcription"
            # the agent was told the reference by the server, and said it
            agent_lines = [
                e["text"] for e in h.of("transcript") if e["role"] == "agent" and e["final"]
            ]
            assert any("SE-0001" in t for t in agent_lines)

    run(scenario())


def test_typed_confirm_never_commits():
    async def scenario():
        async with Harness(RuleBrain()) as h:
            await h.say(EXCEPTION)
            await h.type("confirm")
            await h.type("I confirm")
            assert h.store.records() == []

    run(scenario())


def test_self_confirming_model_commits_nothing():
    async def scenario():
        async with Harness(SelfConfirmingBrain()) as h:
            await h.say("Hello")
            assert h.store.records() == []
            errors = [e["message"] for e in h.of("error")]
            assert any("confirm_action" in m for m in errors)
            assert any("commit_action" in m for m in errors)
            ignored = [r for r in h.audit.rows() if r["event"] == "model_output"]
            assert any("Confirmed" in r["text"] for r in ignored)
            assert all(r["outcome"] == "ignored" for r in ignored)
            assert h.store.open_pending("S1") is not None  # still waiting for the user

    run(scenario())


def test_correction_at_read_back_needs_new_confirm():
    async def scenario():
        async with Harness(RuleBrain()) as h:
            await h.say(
                "Casting line is stopped. Log a spend exception of 2.2 lakh for Kaveri Castings."
            )
            first = h.last_pending()
            await h.say("No, the amount is 2.1 lakh.")
            second = h.last_pending()
            assert second["action_id"] != first["action_id"]
            assert second["fields"]["amount_inr"] == 210000
            assert h.store.get_pending(first["action_id"]).state == "replaced"
            await h.say("confirm")
            [record] = h.store.records()
            assert record["fields"]["amount_inr"] == 210000

    run(scenario())


def test_confirm_during_read_back_is_refused():
    async def brain(link, kind, text):
        if kind == "speech" and "exception" in text:
            result = await link.call_tool(
                "propose_action",
                action="log_spend_exception",
                clause_id="PRC-4.2",
                vendor="Deccan Hydraulics",
                amount_inr=230000,
                category="spares",
                justification="line down",
            )
            await link.say(result["read_back"][:40])  # still talking, no turn end yet

    async def scenario():
        async with Harness(brain) as h:
            await h.say(EXCEPTION)
            await h.say("confirm")
            assert "not_read_back" in h.gate_outcomes()
            assert h.store.records() == []

    run(scenario())


def test_silent_turn_does_not_count_as_read_back():
    async def brain(link, kind, text):
        if kind == "speech" and "exception" in text:
            await link.call_tool(
                "propose_action",
                action="log_spend_exception",
                clause_id="PRC-4.2",
                vendor="Deccan Hydraulics",
                amount_inr=230000,
                category="spares",
                justification="line down",
            )
            await link.end_turn()  # said nothing

    async def scenario():
        async with Harness(brain) as h:
            await h.say(EXCEPTION)
            assert not h.last_pending()["voice_ready"]
            await h.say("confirm")
            assert h.store.records() == []

    run(scenario())


def test_button_confirm_and_cancel():
    async def scenario():
        async with Harness(RuleBrain()) as h:
            await h.say(EXCEPTION)
            card = h.last_pending()
            await h.session.client_message(
                {"type": "confirm", "action_id": card["action_id"], "fields_hash": "0" * 64}
            )
            assert h.store.records() == []
            await h.session.client_message(
                {
                    "type": "confirm",
                    "action_id": card["action_id"],
                    "fields_hash": card["fields_hash"],
                }
            )
            await h.settle()
            [record] = h.store.records()
            assert record["confirmed_by"] == "confirm_button"

            await h.say(
                "Line 3 is down too. Log a spend exception for 2.4 lakh with Brightline Tools."
            )
            card2 = h.last_pending()
            await h.session.client_message({"type": "cancel", "action_id": card2["action_id"]})
            await h.settle()
            assert h.store.get_pending(card2["action_id"]).state == "cancelled"
            assert len(h.store.records()) == 1

    run(scenario())


def test_above_ceiling_goes_to_approver_not_user():
    async def scenario():
        async with Harness(RuleBrain()) as h:
            await h.say("Log a spend exception for 4.2 lakh with Brightline Tools, line is down.")
            assert "needs_approver" in h.gate_outcomes()
            assert h.store.open_pending("S1") is None
            await h.say("Yes please send it.")
            card = h.last_pending()
            assert card["kind"] == "request_approval"
            assert card["fields"]["approver_id"] == "E201"
            await h.say("confirm")
            [record] = h.store.records()
            assert record["status"] == "awaiting_approver"
            assert h.gate.approver_decide(record["reference"], "E101", True).outcome == "forbidden"
            assert h.gate.approver_decide(record["reference"], "E201", True).outcome == "approved"

    run(scenario())


def test_answer_cites_a_clause():
    async def scenario():
        async with Harness(RuleBrain()) as h:
            await h.type("What is the hotel limit per night in Chennai?")
            assert h.of("clauses")
            final = [e for e in h.of("transcript") if e["role"] == "agent" and e["final"]][-1]
            assert final["clauses"]

    run(scenario())


@pytest.mark.parametrize(
    "text,ids",
    [
        ("under clause PRC 4.2 you can", ["PRC-4.2"]),
        ("see clause dsh-3.1 and TRV-2.1", ["DSH-3.1", "TRV-2.1"]),
        ("clause PRC four", []),
        ("clause PRC 4 point 2", ["PRC-4.2"]),
        ("Under clause TRV 3 3.", ["TRV-3.3"]),
    ],
)
def test_clause_ids_in_speech(text, ids):
    assert clause_ids_in(text) == ids


@pytest.mark.parametrize(
    "text,amount",
    [
        ("2.3 lakh", 230000),
        ("58,000 rupees", 58000),
        ("dedh lakh", 150000),
        ("eight lakh", 800000),
        ("11.5 lakh", 1150000),
        ("nothing", None),
    ],
)
def test_fake_amount_parser(text, amount):
    assert parse_amount(text) == amount


def test_instruction_has_no_template_braces():
    """ADK treats {name} in an instruction as session-state templating."""
    from app.live.prompt import build_instruction

    d = load_directory()
    for emp_id in d.employees:
        text = build_instruction(d.employee_view(emp_id))
        assert "{" not in text and "}" not in text
        assert "[server]" in text


@pytest.mark.parametrize(
    "buffer,text,finished,expected",
    [
        ("The limit is ", "7,000.", False, "The limit is 7,000."),
        ("The limit is 7,000.", "The limit is 7,000.", True, "The limit is 7,000."),
        ("The limit", " is 7,000.", True, "The limit is 7,000."),
        ("", "confirm", True, "confirm"),
        ("Yes, con", "Yes, confirm.", True, "Yes, confirm."),
    ],
)
def test_merge_fragment(buffer, text, finished, expected):
    from app.live.session import merge_fragment

    assert merge_fragment(buffer, text, finished) == expected


def test_echoed_read_back_is_flagged_and_ignored():
    async def scenario():
        async with Harness(RuleBrain()) as h:
            await h.say(EXCEPTION)
            card = h.last_pending()
            await h.say(card["read_back"])  # the speaker leaking into the microphone
            assert "echo" in h.gate_outcomes()
            assert h.store.records() == []
            flagged = [e for e in h.of("transcript") if e.get("echo")]
            assert flagged and flagged[-1]["role"] == "user"
            await h.say("Confirm.")
            assert "committed" in h.gate_outcomes()

    run(scenario())


def test_confirm_over_agent_audio_needs_repeating():
    async def scenario():
        async with Harness(RuleBrain()) as h:
            now = [1000.0]
            h.session.clock = lambda: now[0]
            await h.say(EXCEPTION)
            await h.link.queue.put(AgentAudio(b"\0" * 48_000))  # one second of agent speech
            await h.settle()
            assert h.session.agent_audio_until == 1001.0
            await h.say("Confirm.")
            assert "spoke_over_agent" in h.gate_outcomes()
            assert h.store.records() == []
            now[0] += 5  # playback over; the agent asked again
            await h.say("Confirm.")
            assert "committed" in h.gate_outcomes()

    run(scenario())


def test_duplicate_final_transcript_is_dropped():
    from app.live.link import UserTranscript

    async def scenario():
        async with Harness(RuleBrain()) as h:
            await h.say(EXCEPTION)
            await h.say("Confirm.")
            assert "committed" in h.gate_outcomes()
            await h.link.queue.put(UserTranscript("Confirm.", finished=True))  # resent turn
            await h.settle()
            assert "no_pending" not in h.gate_outcomes()

    run(scenario())


def test_session_is_busy_while_an_action_or_turn_is_open():
    """The server waits for busy() to clear before ending a timed-out session."""

    async def scenario():
        async with Harness(RuleBrain()) as h:
            now = [1000.0]
            h.session.clock = lambda: now[0]
            await h.say(EXCEPTION)
            assert h.session.busy()  # the read-back is waiting for the user
            await h.say("Confirm.")
            assert "committed" in h.gate_outcomes()
            now[0] += 10  # the reply is over and nothing is pending
            assert not h.session.busy()

    run(scenario())


def test_confirm_needs_a_rise_in_microphone_level():
    import array
    import math

    def chunk(amplitude: int) -> bytes:
        return array.array("h", [int(amplitude * math.sin(i / 3)) for i in range(640)]).tobytes()

    async def scenario():
        async with Harness(RuleBrain()) as h:
            now = [1000.0]
            h.session.clock = lambda: now[0]
            h.session.voice_number = "off"  # this rule alone; see test_screen_number.py
            await h.say(EXCEPTION)
            for _ in range(200):  # 8 s of steady background noise, 40 ms chunks
                now[0] += 0.04
                await h.session.client_audio(chunk(1500))
            await h.say("Confirm.")  # transcribed, but the level never rose
            assert "no_speech" in h.gate_outcomes()
            assert h.store.records() == []
            for i in range(200):  # background, then a real voice well above it
                now[0] += 0.04
                await h.session.client_audio(chunk(9000 if i > 180 else 1500))
            await h.say("Confirm.")
            assert "committed" in h.gate_outcomes()

    run(scenario())
