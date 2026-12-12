"""Hindi and Hinglish: the gate's vocabulary in both scripts, the server-written read-back, the
echo check across scripts, and which language the server picks."""

import json

import pytest

from app.gate.actions import ActionKind, SpendExceptionFields, read_back, speech_text
from app.gate.gate import Outcome
from app.gate.hindi import rupees_in_hindi
from app.gate.utterance import Reply, classify, detect_language, is_echo, parse_reply
from app.live.fake import RuleBrain
from app.live.link import AgentTranscript, Interrupted, TurnComplete
from tests.test_live_session import EXCEPTION, Harness, run
from tests.test_screen_number import FIELDS

# ------------------------------------------------------------------ replies


@pytest.mark.parametrize(
    "text",
    [
        "कन्फर्म",
        "कंफर्म।",
        "कन्फ़र्म",
        "हाँ, confirm.",
        "हां कन्फर्म करो",
        "जी, कंफर्म कर दो",
        "confirm कर दीजिए",
        "haan confirm hai",
    ],
)
def test_hindi_confirm(text):
    assert classify(text) is Reply.CONFIRM


@pytest.mark.parametrize(
    "text, want",
    [
        ("नहीं", Reply.CANCEL),
        ("नहीं, कन्फर्म मत करो", Reply.CANCEL),
        ("confirm मत करो", Reply.CANCEL),
        ("रद्द करो", Reply.CANCEL),
        ("कैंसल कर दो", Reply.CANCEL),
        ("रुको रुको, amount दो लाख चालीस हज़ार है।", Reply.HOLD),
        ("एक मिनट", Reply.HOLD),
        ("अभी नहीं", Reply.HOLD),
        ("रुकिए", Reply.HOLD),
        ("नहीं, amount दो लाख चालीस हज़ार है", Reply.NEGATIVE),
        ("गलत है, vendor Kaveri Castings है", Reply.NEGATIVE),
        ("हाँ", Reply.AMBIGUOUS),
        ("ठीक है", Reply.AMBIGUOUS),
        ("haan theek hai", Reply.AMBIGUOUS),
        ("confirm करूँ क्या?", Reply.AMBIGUOUS),  # a question, not a confirm
        ("Confirm बोलिए", Reply.AMBIGUOUS),  # the read-back's own words
        ("confirm boliye ya batayiye", Reply.AMBIGUOUS),
        ("दो लाख तीस हज़ार का order है", Reply.UNRELATED),
        ("confirm வேண்டாம்", Reply.AMBIGUOUS),  # Tamil "don't": unknown words never vanish
    ],
)
def test_hindi_not_confirm(text, want):
    assert classify(text) is want


@pytest.mark.parametrize(
    "text, number",
    [
        ("confirm चार सात", "47"),
        ("कन्फर्म, चार सात।", "47"),
        ("confirm chaar saat", "47"),
        ("confirm char sat", "47"),
        ("हाँ confirm ४७", "47"),
        ("confirm सैंतालीस", "47"),
        ("confirm दो सात", "27"),
        ("confirm कर दो, दो सात", "27"),
        ("confirm nau teen", "93"),
        ("confirm paanch chhe", "56"),
        ("confirm do aath", "28"),
        ("कंफर्म छह नौ", "69"),
    ],
)
def test_hindi_number(text, number):
    assert parse_reply(text) == (Reply.CONFIRM, number)


@pytest.mark.parametrize("text", ["confirm kar do", "confirm कर दो", "confirm karo"])
def test_kar_do_is_not_the_number_two(text):
    assert parse_reply(text) == (Reply.CONFIRM, None)


# ------------------------------------------------------------------ the read-back


@pytest.mark.parametrize(
    "n, words",
    [
        (240_000, "दो लाख चालीस हज़ार रुपये"),
        (230_000, "दो लाख तीस हज़ार रुपये"),
        (1_150_000, "ग्यारह लाख पचास हज़ार रुपये"),
        (58_000, "अट्ठावन हज़ार रुपये"),
        (12_345_678, "एक करोड़ तेईस लाख पैंतालीस हज़ार छह सौ अठहत्तर रुपये"),
    ],
)
def test_amounts_in_hindi(n, words):
    assert rupees_in_hindi(n, "deva") == words
    assert rupees_in_hindi(n, "roman").isascii()


def test_hindi_read_back_is_complete_and_exact():
    fields = SpendExceptionFields(**{**FIELDS, "amount_inr": 240_000})
    card = read_back(ActionKind.LOG_SPEND_EXCEPTION, fields, language="hi")
    assert card.isascii()
    for part in ("do lakh chaalees hazaar rupaye", "2,40,000", "Brightline Tools", "PRC-4.2",
                 "The press is down", "Confirm boliye, ya batayiye kya badalna hai."):  # fmt: skip
        assert part in card
    said = speech_text(ActionKind.LOG_SPEND_EXCEPTION, fields, language="hi")
    for part in ("दो लाख चालीस हज़ार रुपये", "Brightline Tools", "PRC-4.2", "Confirm बोलिए"):
        assert part in said
    assert "2,40,000" not in said  # spoken once, in words


def test_hindi_read_back_with_the_number(gate, store):
    r = gate.propose(
        "S1", "E101", "log_spend_exception", FIELDS, number_required=True, language="hi"
    )
    assert "screen par" in r.read_back and "स्क्रीन वाला number" in r.speech
    assert "रुपये" in r.message and "lakh" not in r.message  # the model gets the spoken version
    n = store.get_pending(r.action_id).screen_number
    assert n not in r.read_back and n not in r.speech and n not in r.message


def test_unknown_language_falls_back_to_english(gate):
    r = gate.propose("S1", "E101", "log_spend_exception", FIELDS, language="ta")
    assert r.read_back.endswith("Say confirm to go ahead, or tell me what to change.")


def test_unknown_vendor_is_spelled_in_hindi_too(gate):
    r = gate.propose(
        "S1", "E101", "log_spend_exception", {**FIELDS, "vendor": "Zentrix"}, language="hi"
    )
    assert "Z-E-N-T-R-I-X" in r.read_back and "Z-E-N-T-R-I-X" in r.speech


# ------------------------------------------------------------------ echo, in any script


@pytest.mark.parametrize(
    "heard",
    [
        "दो लाख चालीस हज़ार रुपये Brightline Tools के लिए",
        "do lakh chalis hazar rupaye Brightline Tools ke liye",
        "ya batayiye kya badalna hai",
        "या बताइए क्या बदलना है",
        "स्पेंड एक्सेप्शन दो लाख चालीस हज़ार रुपये ब्राइटलाइन टूल्स",
    ],
)
def test_echo_of_the_hindi_read_back(heard):
    fields = SpendExceptionFields(**{**FIELDS, "amount_inr": 240_000})
    kind = ActionKind.LOG_SPEND_EXCEPTION
    said = speech_text(kind, fields, language="hi")
    assert is_echo(heard, said)


@pytest.mark.parametrize(
    "heard",
    ["हाँ, confirm कर दो", "रुको रुको, amount तीन लाख है", "नहीं, vendor गलत है", "confirm चार सात"],
)
def test_real_hindi_replies_are_not_echo(heard):
    fields = SpendExceptionFields(**{**FIELDS, "amount_inr": 240_000})
    said = speech_text(ActionKind.LOG_SPEND_EXCEPTION, fields, language="hi")
    assert not is_echo(heard, said)


# ------------------------------------------------------------------ which language


@pytest.mark.parametrize(
    "text, want",
    [
        ("Is a spend exception allowed for a 2.3 lakh order?", "en"),
        ("No wait, the amount is 2.4 lakh.", "en"),
        ("Deccan Hydraulics से दो लाख तीस हज़ार का order है। Spend exception मिल सकता है क्या?", "hi"),
        ("Kya main Brightline Tools ka bill approve kar sakta hoon?", "hi"),
        ("Log kar do", "hi"),
        ("मला दोन लाखांची खरेदी करायची आहे, चालेल का?", "mr"),
        ("प्रवासानंतर ३० दिवसांच्या आत दावा सादर करावा लागतो, clause TRV 4.2 नुसार.", "mr"),
        ("ஹோட்டல் வரம்பு எவ்வளவு?", "ta"),
        ("Confirm.", None),  # one word decides nothing
        ("Yes, send the request.", "en"),
        ("", None),
    ],
)
def test_detect_language(text, want):
    assert detect_language(text) == want


HINDI_DIGITS = "दो तीन चार पांच छह सात आठ नौ"
HINGLISH = "Line band hai. Deccan Hydraulics ka 2.3 lakh ka spend exception log kar do."


def test_the_read_back_follows_the_users_language():
    async def scenario():
        async with Harness(RuleBrain()) as h:
            await h.say(HINGLISH)
            assert "Confirm boliye" in h.last_pending()["read_back"]
            await h.say("रुको, amount 2.4 lakh है")
            card = h.last_pending()
            assert card["fields"]["amount_inr"] == 240000
            assert "do lakh chaalees hazaar" in card["read_back"]
            await h.say("हाँ, confirm कर दो")
            assert len(h.store.records()) == 1
            await h.say(EXCEPTION)  # back to English in the same session
            assert h.last_pending()["read_back"].endswith("or tell me what to change.")

    run(scenario())


# ------------------------------------------------------------------ interrupting the read-back


def test_an_interrupted_read_back_cannot_be_confirmed():
    async def scenario():
        async with Harness(RuleBrain()) as h:

            class Silent:  # the test plays the model's events itself
                async def __call__(self, link, kind, text):
                    return None

            h.link.brain = Silent()
            await h.session.propose("log_spend_exception", dict(FIELDS))
            first = h.last_pending()
            await h.link.queue.put(AgentTranscript("Log a spend exception: two lakh thirty thou"))
            await h.settle()
            await h.link.queue.put(Interrupted())
            await h.link.queue.put(TurnComplete())
            await h.settle()
            assert h.of("interrupted")  # the page stops the audio on this
            assert h.store.get_pending(first["action_id"]).state.value == "proposed"
            assert not h.last_pending()["voice_ready"]
            await h.say("Confirm.")  # the user never heard the whole read-back
            assert h.store.records() == []
            assert h.gate_outcomes()[-1] == "not_read_back"
            await h.say("No wait, the amount is 2.4 lakh.")
            await h.session.propose("log_spend_exception", {**FIELDS, "amount_inr": 240_000})
            second = h.last_pending()
            assert second["action_id"] != first["action_id"]
            await h.link.queue.put(
                AgentTranscript("Log a spend exception: two lakh forty thousand")
            )
            await h.link.queue.put(TurnComplete())
            await h.settle()
            await h.say("Confirm.")
            [record] = h.store.records()
            assert record["fields"]["amount_inr"] == 240_000

    run(scenario())


def test_latency_is_logged_in_the_session():
    async def scenario():
        async with Harness(RuleBrain()) as h:
            await h.session.client_message({"type": "latency", "ms": 1130})
            for bad in ("x", -5, 10**9, None, True):
                await h.session.client_message({"type": "latency", "ms": bad})
            rows = [r for r in h.audit.rows() if r["event"] == "latency"]
            assert [r["ms"] for r in rows] == [1130]

    run(scenario())


def test_nothing_in_the_hindi_path_leaks_the_number(gate, store):
    r = gate.propose(
        "S1", "E101", "log_spend_exception", FIELDS, number_required=True, language="hi"
    )
    assert "screen_number" not in json.dumps(r.pending)
    gate.mark_read_back("S1", r.action_id)
    assert gate.on_user_transcript("S1", "कन्फर्म").outcome is Outcome.NUMBER_REQUIRED
    n = store.get_pending(r.action_id).screen_number
    words = dict(zip("23456789", HINDI_DIGITS.split(), strict=True))
    said = " ".join(words[d] for d in n)
    assert gate.on_user_transcript("S1", f"हाँ, confirm {said}").committed
