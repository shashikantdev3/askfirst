"""The number on the screen: proof that the person saying "confirm" can see this card.

A bystander, the agent's echo and background noise cannot know it, and neither can the model: it
is shown only on the client's card.
"""

import json

import pytest

from app.gate.gate import Outcome
from app.gate.store import PendingState
from app.gate.utterance import Reply, parse_reply
from app.live.fake import RuleBrain
from app.tools import ToolBox
from tests.test_live_session import EXCEPTION, Harness, run

FIELDS = {
    "vendor": "Brightline Tools",
    "amount_inr": 230_000,
    "category": "spares",
    "justification": "The press is down",
    "clause_id": "PRC-4.2",
}


def propose(gate, number=True, **changes):
    r = gate.propose(
        "S1", "E101", "log_spend_exception", {**FIELDS, **changes}, number_required=number
    )
    gate.mark_read_back("S1", r.action_id)
    return gate.store.get_pending(r.action_id)


def wrong(number: str) -> str:
    return "23" if number != "23" else "45"


# ------------------------------------------------------------------ hearing the number


@pytest.mark.parametrize(
    "text",
    [
        "Confirm 47.",
        "confirm 4 7",
        "Confirm, 4-7.",
        "confirm four seven",
        "Confirm. Four, seven.",
        "confirm forty seven",
        "Confirm forty-seven",
        "confirm fourty seven",
        "confirm for seven",  # how transcription sometimes writes "four seven"
        "Yes, confirm four seven",
        "four seven confirm",
        "Confirm, the number is 47",
    ],
)
def test_confirm_with_number_is_understood(text):
    assert parse_reply(text) == (Reply.CONFIRM, "47")


@pytest.mark.parametrize(
    "text, reply, number",
    [
        ("confirm", Reply.CONFIRM, None),
        ("confirm two eight", Reply.CONFIRM, "28"),
        ("confirm to eight", Reply.CONFIRM, "28"),
        ("confirm seven", Reply.CONFIRM, "7"),
        ("confirm forty", Reply.CONFIRM, "40"),
        ("confirm seventeen", Reply.CONFIRM, "17"),
        ("confirm to go ahead", Reply.AMBIGUOUS, None),  # the read-back's own words
        ("confirm 2.4 lakh", Reply.AMBIGUOUS, "24"),
        ("don't confirm four seven", Reply.CANCEL, "47"),
        ("say confirm four seven", Reply.AMBIGUOUS, "47"),
        ("four seven", Reply.UNRELATED, "47"),
    ],
)
def test_other_replies(text, reply, number):
    assert parse_reply(text) == (reply, number)


# ------------------------------------------------------------------ the gate


def test_number_has_two_different_digits_from_2_to_9(gate):
    seen = set()
    for i in range(60):
        n = propose(gate, amount_inr=100_000 + i).screen_number
        assert len(n) == 2 and n[0] != n[1] and set(n) <= set("23456789")
        seen.add(n)
    assert len(seen) > 15  # random, and new for every new pending action


def test_plain_confirm_is_not_enough_when_the_number_is_required(gate, store):
    p = propose(gate)
    r = gate.on_user_transcript("S1", "Confirm.")
    assert r.outcome is Outcome.NUMBER_REQUIRED
    assert store.records() == []
    assert store.get_pending(p.action_id).screen_number == p.screen_number  # not used up
    assert gate.on_user_transcript("S1", f"Confirm {p.screen_number}").committed


def test_right_number_commits_even_over_the_agent_or_in_noise(gate):
    """The agent and the noise cannot know the number, so it is stronger than both checks."""
    p = propose(gate)
    r = gate.on_user_transcript(
        "S1", f"confirm {p.screen_number}", during_agent_audio=True, speech_margin_db=0.5
    )
    assert r.committed


def test_half_a_number_is_asked_again_without_using_a_try(gate, store):
    p = propose(gate)
    r = gate.on_user_transcript("S1", f"Confirm {p.screen_number[0]}.")
    assert r.outcome is Outcome.NUMBER_REQUIRED
    now = store.get_pending(p.action_id)
    assert now.screen_number == p.screen_number and now.number_tries == 0


def test_number_does_not_skip_the_read_back(gate, store):
    r = gate.propose("S1", "E101", "log_spend_exception", FIELDS, number_required=True)
    n = store.get_pending(r.action_id).screen_number
    assert gate.on_user_transcript("S1", f"confirm {n}").outcome is Outcome.NOT_READ_BACK
    assert store.records() == []


def test_wrong_number_gives_a_new_number_then_voice_is_off(gate, store):
    p = propose(gate)
    first = p.screen_number
    r = gate.on_user_transcript("S1", f"confirm {wrong(first)}")
    assert r.outcome is Outcome.WRONG_NUMBER
    second = store.get_pending(p.action_id).screen_number
    assert second != first
    assert not gate.on_user_transcript("S1", f"confirm {first}").committed  # the old one is dead
    now = store.get_pending(p.action_id)
    assert now.voice_off and now.state is PendingState.READ_BACK
    r = gate.on_user_transcript("S1", f"confirm {now.screen_number or second}")
    assert r.outcome is Outcome.VOICE_OFF
    assert store.records() == []
    # the button still works: a click on this screen is its own proof
    assert gate.on_button_confirm("S1", p.action_id, p.fields_hash).committed


def test_voice_can_still_cancel_when_voice_confirm_is_off(gate, store):
    p = propose(gate)
    for _ in range(2):
        n = store.get_pending(p.action_id).screen_number
        gate.on_user_transcript("S1", f"confirm {wrong(n)}")
    assert gate.on_user_transcript("S1", "cancel it").outcome is Outcome.CANCELLED


def test_quiet_place_is_unchanged(gate):
    p = propose(gate, number=False)
    assert p.screen_number is None and not p.number_required
    assert gate.on_user_transcript("S1", "Confirm.").committed


def test_confirm_with_stray_digits_is_not_a_plain_confirm(gate, store):
    propose(gate, number=False)
    assert gate.on_user_transcript("S1", "confirm 47").outcome is Outcome.REASK
    assert store.records() == []


def test_number_can_be_switched_on_while_waiting(gate, store):
    p = propose(gate, number=False)
    gate.require_number("S1", p.action_id, "background noise")
    assert store.get_pending(p.action_id).screen_number
    assert gate.on_user_transcript("S1", "Confirm.").outcome is Outcome.NUMBER_REQUIRED


def test_a_changed_action_gets_its_own_number(gate, store):
    p = propose(gate)
    q = propose(gate, amount_inr=240_000)
    assert q.action_id != p.action_id and q.number_required and q.screen_number


# ------------------------------------------------------------------ the number never leaks


def test_number_is_not_in_anything_the_model_gets(gate, store, audit, ctx):
    box = ToolBox(
        gate=gate, search=lambda q: [], lookup_employee=lambda i: None, number_required=lambda: True
    )
    out = box.dispatch(
        ctx, "propose_action", {"action": "log_spend_exception", "fields": {**FIELDS}}
    )
    n = store.get_pending(out["action_id"]).screen_number
    gate.mark_read_back("S1", out["action_id"])
    assert "screen_number" not in json.dumps(out)
    assert n not in out["read_back"] and n not in out["instruction"]
    assert "the number on your screen" in out["read_back"]
    for said in ("confirm", f"confirm {wrong(n)}"):
        r = gate.on_user_transcript("S1", said)
        assert r.pending is not None and "screen_number" not in r.pending
        assert store.get_pending(out["action_id"]).screen_number not in r.message
        assert "number on their screen" in r.message
    new = store.get_pending(out["action_id"]).screen_number
    for row in audit.rows():
        assert "screen_number" not in row
        assert new not in [v for k, v in row.items() if k not in ("text", "utterance", "ts")]


def test_session_sends_the_number_to_the_client_only():
    async def scenario():
        async with Harness(RuleBrain()) as h:
            sent = []
            await h.session.client_message({"type": "shop_floor", "on": True})
            real = h.link.send_text

            async def spy(text):
                sent.append(text)
                await real(text)

            h.link.send_text = spy
            await h.say(EXCEPTION)
            card = h.last_pending()
            n = card["screen_number"]
            assert card["number_required"] and len(n) == 2
            await h.say("Confirm.")
            assert h.store.records() == []
            assert h.gate_outcomes()[-1] == "number_required"
            assert any("number on their screen" in t for t in sent)
            await h.say(f"Confirm {' '.join(n)}.")
            assert len(h.store.records()) == 1
            spoken = [e["text"] for e in h.of("transcript") if e["role"] == "agent"]
            assert not any(n in t for t in sent + spoken)

    run(scenario())


def test_shop_floor_mode_upgrades_a_waiting_action():
    async def scenario():
        async with Harness(RuleBrain()) as h:
            await h.say(EXCEPTION)
            assert not h.last_pending()["number_required"]
            await h.session.client_message({"type": "shop_floor", "on": True})
            assert h.last_pending()["screen_number"]

    run(scenario())


def speech(level_db: float, n: int = 640) -> bytes:
    import array
    import math

    amp = int(32768 * math.sqrt(2) * 10 ** (level_db / 20))
    return array.array(
        "h", [int(amp * math.sin(2 * math.pi * 1000 * i / 16000)) for i in range(n)]
    ).tobytes()


@pytest.mark.parametrize("mode, noisy, want", [
    ("noisy", -60, False), ("noisy", -32, True), ("always", -60, True), ("off", -32, False),
])  # fmt: skip
def test_background_noise_turns_it_on(mode, noisy, want):
    async def scenario():
        async with Harness(RuleBrain()) as h:
            t = [100.0]
            h.session.clock = lambda: t[0]
            h.session.voice_number = mode
            for _ in range(200):
                t[0] += 0.04
                await h.session.client_audio(speech(noisy))
            t[0] += 1
            await h.say(EXCEPTION)
            assert bool(h.last_pending()["number_required"]) is want

    run(scenario())


def test_noise_that_starts_while_waiting_turns_it_on():
    async def scenario():
        async with Harness(RuleBrain()) as h:
            t = [100.0]
            h.session.clock = lambda: t[0]
            for _ in range(200):
                t[0] += 0.04
                await h.session.client_audio(speech(-70))
            await h.say(EXCEPTION)
            assert not h.last_pending()["number_required"]
            for _ in range(250):
                t[0] += 0.04
                await h.session.client_audio(speech(-30))
            assert h.last_pending()["number_required"]

    run(scenario())


def test_a_quieter_second_voice_is_asked_for_the_number():
    """Quiet room, but the confirm is much quieter than the user's own turns."""

    async def scenario():
        async with Harness(RuleBrain()) as h:
            t = [100.0]
            h.session.clock = lambda: t[0]

            async def talk(text, level):
                for _ in range(240):
                    t[0] += 0.04
                    await h.session.client_audio(speech(-75))
                for _ in range(30):
                    t[0] += 0.04
                    await h.session.client_audio(speech(level))
                await h.say(text)

            await talk(EXCEPTION, -20)
            assert not h.last_pending()["number_required"]
            await talk("Confirm.", -27)
            assert h.store.records() == []
            assert h.gate_outcomes()[-1] == "number_required"
            await talk("Confirm " + h.last_pending()["screen_number"], -20)
            assert len(h.store.records()) == 1

    run(scenario())
