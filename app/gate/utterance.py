"""Classify the user's reply to a read-back.

Deliberately strict. Only a short reply built from a confirm word plus harmless filler counts as
CONFIRM. Any negation anywhere wins over everything else. "Yes" or "go ahead" on their own are
AMBIGUOUS: the agent asks once more for the word "confirm". This trades a little friction for the
guarantee that noise or a half-heard sentence cannot commit an action.
"""

from __future__ import annotations

import re
from enum import StrEnum


class Reply(StrEnum):
    CONFIRM = "confirm"
    CANCEL = "cancel"  # a clear no: drop the pending action
    HOLD = "hold"  # wait / not yet: keep it pending, do nothing
    NEGATIVE = "negative"  # a negation plus other words, usually a correction
    AMBIGUOUS = "ambiguous"  # sounds positive but is not an explicit, short confirm
    UNRELATED = "unrelated"  # no yes or no signal at all
    EMPTY = "empty"  # silence or noise only


CONFIRM_WORDS = frozenset({"confirm", "confirmed", "confirming"})
MAX_CONFIRM_TOKENS = 4  # a confirm is a short standalone reply, never part of a sentence

# The only words allowed before the confirm word ("yes confirm", "haan confirm karo"). Anything
# else in front, such as "say confirm to go ahead" from an echoed read-back, is not a confirm.
LEAD_WORDS = frozenset(
    ["yes", "yeah", "yep", "yup", "ok", "okay", "please", "i", "so", "haan", "hanji", "ji"]
)

ECHO_THRESHOLD = 0.6  # share of the user's word pairs that also appear in the agent's speech

# Words allowed next to a confirm word. None of them can change what "confirm" means.
FILLER = frozenset(
    [
        "yes",
        "yeah",
        "yep",
        "yup",
        "ok",
        "okay",
        "please",
        "i",
        "it",
        "that",
        "this",
        "sure",
        "go",
        "ahead",
        "and",
        "so",
        "right",
        "correct",
        "fine",
        "thanks",
        "thank",
        "you",
        "the",
        "action",
        "one",
        "uh",
        "um",
        "hmm",
        "now",
        "all",
        "good",
        "looks",
        "haan",
        "ha",
        "han",
        "ji",
        "hanji",
        "karo",
        "kar",
        "kardo",
        "do",
        "dijiye",
    ]
)

AFFIRMATIVE = frozenset(
    [
        "yes",
        "yeah",
        "yep",
        "yup",
        "ok",
        "okay",
        "sure",
        "correct",
        "right",
        "fine",
        "haan",
        "hanji",
        "ji",
        "proceed",
        "done",
        "agreed",
        "absolutely",
        "definitely",
    ]
)
AFFIRMATIVE_PHRASES = ("go ahead", "do it", "sounds good", "looks good")

HOLD_PHRASES = (
    "wait",
    "hold on",
    "hold it",
    "not yet",
    "one sec",
    "one second",
    "a moment",
    "hang on",
    "abhi nahi",
    "ruko",
    "ruk jao",
)

NEGATION_WORDS = frozenset(
    [
        "no",
        "not",
        "don't",
        "dont",
        "never",
        "nope",
        "nah",
        "cancel",
        "stop",
        "wait",
        "hold",
        "nahi",
        "nahin",
        "mat",
        "ruko",
        "wrong",
        "incorrect",
        "abort",
        "neither",
        "nor",
        "without",
        "unconfirm",
        "change",
        "forget",
        "hang",
    ]
)

# A reply made only of these words (with at least one negation) is a plain "cancel".
CANCEL_VOCAB = (
    NEGATION_WORDS
    | CONFIRM_WORDS
    | frozenset(
        ["do", "it", "that", "this", "the", "action", "please", "i", "just", "karo", "mind"]
    )
)

_TOKEN = re.compile(r"[a-z]+(?:'[a-z]+)?")


def normalise(text: str | None) -> list[str]:
    text = (text or "").lower().replace("’", "'").replace("`", "'")
    return _TOKEN.findall(text)


def _is_negation(token: str) -> bool:
    return token in NEGATION_WORDS or token.endswith("n't")


def _contains_phrase(joined: str, phrases: tuple[str, ...]) -> bool:
    return any(re.search(rf"\b{re.escape(p)}\b", joined) for p in phrases)


def classify(text: str | None) -> Reply:
    tokens = normalise(text)
    if not tokens:
        return Reply.EMPTY
    joined = " ".join(tokens)
    words = set(tokens)

    if _contains_phrase(joined, HOLD_PHRASES):
        return Reply.HOLD

    if any(_is_negation(t) for t in tokens):
        if all(t in CANCEL_VOCAB or t.endswith("n't") for t in tokens):
            return Reply.CANCEL  # "no", "cancel it", "don't confirm", "I can't confirm"
        return Reply.NEGATIVE  # "no, the vendor is Brightline"

    if words & CONFIRM_WORDS:
        first = next(i for i, t in enumerate(tokens) if t in CONFIRM_WORDS)
        if (
            len(tokens) <= MAX_CONFIRM_TOKENS
            and all(t in LEAD_WORDS for t in tokens[:first])
            and words <= CONFIRM_WORDS | FILLER
        ):
            return Reply.CONFIRM
        return Reply.AMBIGUOUS  # "can you confirm the amount first", "say confirm to go ahead"

    if words & AFFIRMATIVE or _contains_phrase(joined, AFFIRMATIVE_PHRASES):
        return Reply.AMBIGUOUS
    return Reply.UNRELATED


def _pairs(tokens: list[str]) -> set[tuple[str, str]]:
    return set(zip(tokens, tokens[1:], strict=False))


def echo_score(text: str | None, agent_speech: str | None) -> float:
    """How much of the user's utterance is a copy of what the agent just said, from 0 to 1.

    Word pairs, not single words: a real reply shares single words with the agent ("confirm",
    the vendor) but rarely whole runs of them, while an echo of the speaker repeats them in order.
    Utterances under three words score 0; the confirm rules and the playback window cover them.
    """
    user = normalise(text)
    if len(user) < 3:
        return 0.0
    mine = _pairs(user)
    return len(mine & _pairs(normalise(agent_speech))) / len(mine)


def is_echo(text: str | None, agent_speech: str | None) -> bool:
    return echo_score(text, agent_speech) > ECHO_THRESHOLD
