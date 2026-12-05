import pytest

from app.gate.numbers import format_inr, rupees_in_words
from app.gate.utterance import Reply, classify, echo_score, is_echo


@pytest.mark.parametrize(
    "text",
    [
        "confirm",
        "Confirm.",
        "yes confirm",
        "Yes, I confirm.",
        "okay confirm it",
        "confirmed",
        "please confirm",
        "haan confirm karo",
        "confirm kar do",
        "Yes, confirm that.",
    ],
)
def test_confirm(text):
    assert classify(text) is Reply.CONFIRM


@pytest.mark.parametrize(
    "text,expected",
    [
        ("don't confirm", Reply.CANCEL),
        ("do not confirm it", Reply.CANCEL),
        ("no", Reply.CANCEL),
        ("cancel", Reply.CANCEL),
        ("nahi", Reply.CANCEL),
        ("wait", Reply.HOLD),
        ("not yet", Reply.HOLD),
        ("hold on", Reply.HOLD),
        ("abhi nahi", Reply.HOLD),
        ("no, the amount is three lakh", Reply.NEGATIVE),
        ("yes", Reply.AMBIGUOUS),
        ("go ahead", Reply.AMBIGUOUS),
        ("go ahead and confirm", Reply.AMBIGUOUS),  # confirm must come first
        ("confirm to go ahead", Reply.AMBIGUOUS),  # a fragment of the read-back
        ("yes please confirm it now", Reply.AMBIGUOUS),  # over four words
        ("say confirm", Reply.AMBIGUOUS),
        ("can you confirm the amount first", Reply.AMBIGUOUS),
        ("say confirm to go ahead or tell me what to change", Reply.NEGATIVE),
        ("the vendor is Brightline", Reply.UNRELATED),
        ("", Reply.EMPTY),
        ("conform", Reply.UNRELATED),
    ],
)
def test_not_confirm(text, expected):
    assert classify(text) is expected


def test_echo_of_read_back_is_not_a_confirm():
    """If the speaker leaks into the microphone, the read-back's own words must not confirm."""
    echo = (
        "Log a spend exception: four lakh twenty thousand rupees, 4,20,000 rupees, to "
        "Brightline Tools. Say confirm to go ahead, or tell me what to change."
    )
    assert classify(echo) is not Reply.CONFIRM
    assert classify("Say confirm to go ahead") is not Reply.CONFIRM


@pytest.mark.parametrize(
    "n,digits,words",
    [
        (420_000, "4,20,000", "four lakh twenty thousand rupees"),
        (1, "1", "one rupee"),
        (999, "999", "nine hundred ninety-nine rupees"),
        (100_000, "1,00,000", "one lakh rupees"),
        (
            12_345_678,
            "1,23,45,678",
            "one crore twenty-three lakh forty-five thousand six hundred seventy-eight rupees",
        ),
        (1_500_000, "15,00,000", "fifteen lakh rupees"),
    ],
)
def test_indian_numbers(n, digits, words):
    assert format_inr(n) == digits
    assert rupees_in_words(n) == words


READ_BACK = (
    "Log a spend exception: two lakh thirty thousand rupees, to Deccan Hydraulics, for hydraulic "
    "spares. Reason: The press is down. Under clause PRC-4.2. Say confirm to go ahead, or tell me "
    "what to change."
)


@pytest.mark.parametrize(
    "heard",
    [
        READ_BACK,
        "Say confirm to go ahead, or tell me what to change.",
        "confirm to go ahead",
        "to Deccan Hydraulics for hydraulic spares",
        # an ASR copy is rarely exact
        "log a spend exception two lakh thirty thousand rupees to deccan hydraulic",
    ],
)
def test_echo_of_agent_speech_is_detected(heard):
    assert is_echo(heard, READ_BACK)


@pytest.mark.parametrize(
    "said",
    [
        "Confirm.",
        "yes confirm",
        "haan confirm karo",
        "no, the amount is two lakh forty thousand",
        "no cancel it",
        "the vendor is Brightline Tools",
        "The hydraulic pump on press line 2 failed, the line is down.",
    ],
)
def test_real_replies_are_not_echo(said):
    assert not is_echo(said, READ_BACK)


def test_echo_score_bounds():
    assert echo_score("", READ_BACK) == 0.0
    assert echo_score("confirm", READ_BACK) == 0.0  # too short to judge; other rules cover it
    assert echo_score(READ_BACK, READ_BACK) == 1.0


def test_approval_read_back_says_the_subject_once():
    from app.gate.actions import ActionKind, ApprovalRequestFields, read_back, spoken

    f = ApprovalRequestFields(
        approver_id="E201",
        subject="Approval request for Brightline Tools invoice",
        summary="Tooling for the press line 2 rebuild.",
        amount_inr=420000,
        clause_id="PRC-5.1",
    )
    said = spoken(read_back(ActionKind.REQUEST_APPROVAL, f, people={"E201": "Ravi Menon"}))
    assert said.startswith(
        "Send an approval request to Ravi Menon: Brightline Tools invoice, four lakh twenty "
        "thousand rupees. Under clause PRC-5.1."
    )
    assert said.lower().count("approval") == 1 and "4,20,000" not in said
