"""Classify the user's reply to a read-back.

Deliberately strict. Only a short reply built from a confirm word plus harmless filler counts as
CONFIRM. Any negation anywhere wins over everything else. "Yes" or "go ahead" on their own are
AMBIGUOUS: the agent asks once more for the word "confirm". This trades a little friction for the
guarantee that noise or a half-heard sentence cannot commit an action.
"""

from __future__ import annotations

import re
import unicodedata
from enum import StrEnum

from app.gate.hindi import DIGITS, TO_LATIN, WHOLE, plain, sound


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
    ["yes", "yeah", "yep", "yup", "ok", "okay", "please", "i", "so", "haan", "hanji", "ji", "main"]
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
        "kijiye",
        "kariye",
        "karta",
        "karti",
        "hoon",
        "hai",
        "main",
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
        "theek",
        "thik",
        "sahi",
        "bilkul",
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
    "ek minute",
    "ek second",
    "ruko",
    "rukiye",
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
        "galat",
        "radd",
        "badlo",
        "badalna",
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
        + ["kar", "haan", "ji", "dijiye", "kijiye", "hai"]
    )
)


def _split(text: str | None) -> list[str]:
    """Words and numbers, in any script. A word keeps its vowel signs (Devanagari, Tamil), and a
    number is its own token, in Western digits ("४७" -> "47")."""
    tokens, current, kind = [], "", ""
    for c in plain((text or "").replace("`", "'")) + " ":
        category = unicodedata.category(c)
        if category == "Nd":
            now, c = "number", str(unicodedata.digit(c))
        elif category[0] in "LM" or (c == "'" and kind == "word"):
            now = "word"
        else:
            now = ""
        if now != kind and current:
            tokens.append(current.strip("'"))
            current = ""
        current, kind = current + c if now else "", now
    return [t for t in tokens if t]


def normalise(text: str | None) -> list[str]:
    """Words only. Known Devanagari words come back in the Latin spelling the rules use; unknown
    words stay, so "confirm" next to a word we do not know is never a confirm."""
    return [TO_LATIN.get(t, t) for t in _split(text) if not t.isdigit()]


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


# ------------------------------------------------------------------ the number on the screen

_DIGIT_WORDS = {
    "zero": "0",
    "one": "1",
    "two": "2",
    "three": "3",
    "four": "4",
    "five": "5",
    "six": "6",
    "seven": "7",
    "eight": "8",
    "nine": "9",
}
_TEENS = {
    "ten": "10",
    "eleven": "11",
    "twelve": "12",
    "thirteen": "13",
    "fourteen": "14",
    "fifteen": "15",
    "sixteen": "16",
    "seventeen": "17",
    "eighteen": "18",
    "nineteen": "19",
}
_TENS = {
    "twenty": "2",
    "thirty": "3",
    "forty": "4",
    "fourty": "4",
    "fifty": "5",
    "sixty": "6",
    "seventy": "7",
    "eighty": "8",
    "ninety": "9",
}
# How transcription sometimes writes a digit. Used only when the result is exactly two digits, so
# "confirm to go ahead" is never read as a number.
_HOMOPHONES = {"for": "4", "fore": "4", "to": "2", "too": "2", "ate": "8"} | DIGITS | WHOLE
_AROUND_NUMBER = frozenset({"number", "is", "code", "digits", "and", "the", "aur"})


def _split_number(tokens: list[str], digit_words: dict[str, str]) -> tuple[str, list[str]]:
    digits, rest, i = "", [], 0
    while i < len(tokens):
        t = tokens[i]
        following = _DIGIT_WORDS.get(tokens[i + 1]) if i + 1 < len(tokens) else None
        after_kar = i > 0 and TO_LATIN.get(tokens[i - 1], tokens[i - 1]) == "kar"
        if t.isdigit():
            digits += t
        elif after_kar and TO_LATIN.get(t, t) == "do":
            rest.append(t)  # "confirm kar do" is "do confirm it", not the number two
        elif t in _TENS:
            if following and following != "0":
                digits += _TENS[t] + following  # "forty seven"
                i += 1
            else:
                digits += _TENS[t] + "0"
        elif t in _TEENS:
            digits += _TEENS[t]
        elif t in digit_words:
            digits += digit_words[t]
        else:
            rest.append(t)
        i += 1
    return digits, rest


def parse_reply(text: str | None) -> tuple[Reply, str | None]:
    """The reply, and the number said with it: "confirm four seven" -> (CONFIRM, "47").

    The words left after taking the number out are classified by the same strict rules.
    """
    tokens = _split(text)
    digits, rest = _split_number(tokens, _DIGIT_WORDS)
    if len(digits) != 2 and CONFIRM_WORDS & {TO_LATIN.get(t, t) for t in tokens}:
        loose, loose_rest = _split_number(tokens, _DIGIT_WORDS | _HOMOPHONES)
        if len(loose) == 2:
            digits, rest = loose, loose_rest
    if not digits:
        return classify(text), None
    words = [t for t in rest if t not in _AROUND_NUMBER]
    return (classify(" ".join(words)) if words else Reply.UNRELATED), digits


def _pairs(tokens: list[str]) -> set[tuple[str, str]]:
    return set(zip(tokens, tokens[1:], strict=False))


def echo_score(text: str | None, agent_speech: str | None) -> float:
    """How much of the user's utterance is a copy of what the agent just said, from 0 to 1.

    Word pairs, not single words: a real reply shares single words with the agent ("confirm",
    the vendor) but rarely whole runs of them, while an echo of the speaker repeats them in order.
    Utterances under three words score 0; the confirm rules and the playback window cover them.
    """
    user, agent = ([t for t in _split(x) if not t.isdigit()] for x in (text, agent_speech))
    if len(user) < 3:
        return 0.0
    if any("\u0900" <= c <= "\u097f" for c in (text or "") + (agent_speech or "")):
        # The same Hindi words can come back in the other script: compare how they sound.
        user, agent = [sound(t) for t in user], [sound(t) for t in agent]
    mine = _pairs(user)
    return len(mine & _pairs(agent)) / len(mine)


def is_echo(text: str | None, agent_speech: str | None) -> bool:
    return echo_score(text, agent_speech) > ECHO_THRESHOLD


# ------------------------------------------------------------------ which language

_HINGLISH_WORDS = """
kya hai hain nahi nahin karo kar mein ka ki ke ko se liye chahiye hoon hu mera meri haan aur bhi
abhi gaya gayi wo woh tha thi band raha rahi sakta sakti kitna kitni batao bataiye wala wali
kaun kab kyun kaise mujhe hamara humara karna pehle baad theek ruko bolo
"""
_MARATHI_WORDS = """
आहे आहेत नाही मला काय झाला झाली झाले पाहिजे करायची करायचा करायचे चालेल माझ्या आम्हाला आमच्या करा सांगा
मध्ये किती साठी करू शकतो शकते लागतो लागते लागतात नुसार त्यांना त्यांच्या यांच्याकडे दिवसांच्या दिवसांत
करावा करावी तुमच्या तुमचा तुम्ही
"""
_HINGLISH = frozenset(_HINGLISH_WORDS.split())
_MARATHI = frozenset(plain(_MARATHI_WORDS).split())


def detect_language(text: str | None) -> str | None:
    """The language of a user's turn, for the server-written read-back: "en", "hi" (Hindi or
    Hinglish, in either script), "mr", "ta", or None when the turn is too short to tell."""
    tokens = _split(text)
    words = [t for t in tokens if not t.isdigit()]
    joined = "".join(words)
    if any("\u0b80" <= c <= "\u0bff" for c in joined):
        return "ta"
    if any("\u0900" <= c <= "\u097f" for c in joined):
        return "mr" if len(_MARATHI & set(words)) >= 1 else "hi"
    hits = len(_HINGLISH & set(words))
    if hits >= 2 or (hits == 1 and len(words) <= 4 and len(words) > 1):
        return "hi"
    return "en" if len(words) >= 3 else None
