"""The three actions, their fields, their risk tier, and the read-back text.

Field schemas forbid unknown keys, so a model cannot smuggle in "confirmed": true or a status.
The tier is computed here from the fields, never taken from the model.
"""

from __future__ import annotations

import difflib
import hashlib
import json
import re
from enum import StrEnum
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from app.gate.hindi import rupees_in_hindi
from app.gate.numbers import format_inr, rupees_in_words

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
Short = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
ClauseId = Annotated[
    str, StringConstraints(strip_whitespace=True, pattern=r"^[A-Z]{2,4}-\d+(\.\d+)*$")
]


class ActionKind(StrEnum):
    LOG_SPEND_EXCEPTION = "log_spend_exception"
    FILE_COMPLIANCE_TICKET = "file_compliance_ticket"
    REQUEST_APPROVAL = "request_approval"


class Tier(StrEnum):
    MEDIUM = "medium"  # the user commits it by saying "confirm"
    HIGH = "high"  # only a human approver can complete it


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class SpendExceptionFields(_Strict):
    vendor: Short
    amount_inr: int = Field(gt=0, le=10_000_000_000)
    category: Short
    justification: Text
    clause_id: ClauseId


class ComplianceTicketFields(_Strict):
    category: Literal["data_sharing", "procurement", "travel", "other"]
    summary: Text
    severity: Literal["low", "medium", "high"]
    clause_id: ClauseId


class ApprovalRequestFields(_Strict):
    approver_id: Short
    subject: Short
    summary: Text
    amount_inr: int | None = Field(default=None, gt=0, le=10_000_000_000)
    clause_id: ClauseId


FIELD_MODELS: dict[ActionKind, type[_Strict]] = {
    ActionKind.LOG_SPEND_EXCEPTION: SpendExceptionFields,
    ActionKind.FILE_COMPLIANCE_TICKET: ComplianceTicketFields,
    ActionKind.REQUEST_APPROVAL: ApprovalRequestFields,
}

BASE_TIER: dict[ActionKind, Tier] = {
    ActionKind.LOG_SPEND_EXCEPTION: Tier.MEDIUM,
    ActionKind.FILE_COMPLIANCE_TICKET: Tier.MEDIUM,
    ActionKind.REQUEST_APPROVAL: Tier.HIGH,
}


def fields_hash(kind: ActionKind, fields: BaseModel) -> str:
    """Stable hash of the exact action. Any change to any field gives a new hash."""
    payload = json.dumps(
        {"kind": str(kind), "fields": fields.model_dump(mode="json")},
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _clean(text: str) -> str:
    return text.strip().rstrip(".!?;, ")


_SUBJECT_LEAD = re.compile(
    r"^\s*(?:an?\s+)?(?:approval\s+request|request\s+for\s+approval|approval|request)"
    r"(?:\s+(?:for|of|on|about))?\s*[:,-]?\s*",
    re.I,
)


def _subject(text: str) -> str:
    """'Approval request for Brightline Tools invoice' -> 'Brightline Tools invoice'."""
    out = _SUBJECT_LEAD.sub("", _clean(text)) or _clean(text)
    return out[:1].upper() + out[1:]


def spell(name: str) -> str:
    letters = [c.upper() for c in name if c.isalnum()]
    return "-".join(letters)


VOICE_ENDING = "Say confirm to go ahead, or tell me what to change."
NUMBER_ENDING = "Say confirm and the number on your screen to go ahead, or tell me what to change."
TYPED_ENDING = "Press Confirm on the AskFirst page to go ahead, or tell me what to change."


def read_back(
    kind: ActionKind,
    fields: BaseModel,
    *,
    spell_names: frozenset[str] = frozenset(),
    people: dict[str, str] | None = None,
    ending: str = VOICE_ENDING,
    language: str = "en",
) -> str:
    """Server-written read-back, as the card shows it.

    Amounts are given in words and digits. Any name in spell_names (for example a vendor that is
    not in the vendor master) is also spelled letter by letter.
    """

    if language == "hi":
        return _hindi_read_back(kind, fields, spell_names, people, ending == NUMBER_ENDING)

    def name(value: str) -> str:
        return f"{value}, spelled {spell(value)}" if value in spell_names else value

    if kind is ActionKind.LOG_SPEND_EXCEPTION:
        f: SpendExceptionFields = fields  # type: ignore[assignment]
        body = (
            f"Log a spend exception: {rupees_in_words(f.amount_inr)}, {format_inr(f.amount_inr)}"
            f" rupees, to {name(f.vendor)}, for {f.category}. Reason: {_clean(f.justification)}."
            f" Under clause {f.clause_id}."
        )
    elif kind is ActionKind.FILE_COMPLIANCE_TICKET:
        t: ComplianceTicketFields = fields  # type: ignore[assignment]
        body = (
            f"File a {t.severity} severity {t.category.replace('_', ' ')} compliance ticket:"
            f" {_clean(t.summary)}. Under clause {t.clause_id}."
        )
    else:
        a: ApprovalRequestFields = fields  # type: ignore[assignment]
        amount = (
            f", {rupees_in_words(a.amount_inr)}, {format_inr(a.amount_inr)} rupees"
            if a.amount_inr
            else ""
        )
        approver = (people or {}).get(a.approver_id, a.approver_id)
        # The summary is on the card and goes to the approver; the read-back stays short.
        body = (
            f"Send an approval request to {approver}: {_subject(a.subject)}{amount}."
            f" Under clause {a.clause_id}. The approver decides, not me."
        )
    return f"{body} {ending}"


# ------------------------------------------------------------------ Hindi and Hinglish
# The same facts in the same order, never translated by the model. The card shows Latin letters,
# which any colleague can read. The reason, summary and subject stay as recorded, because the
# register is kept in English.

_HI = {
    "exception": "Spend exception log karna hai: {amount}, {vendor} ke liye."
    " Wajah: {reason}. Clause {clause}.",
    "spelled": "{name}, spelling {letters}",
    "ticket": "{severity} severity ka {category} compliance ticket file karna hai: {summary}."
    " Clause {clause}.",
    "approval": "{approver} ko approval request bhejni hai: {subject}{amount}. Clause {clause}."
    " Faisla approver karenge, main nahi.",
    "voice": "Confirm boliye, ya batayiye kya badalna hai.",
    "number": "Confirm aur screen par dikh raha number boliye, ya batayiye kya badalna hai.",
}


def _hindi_read_back(kind, fields, spell_names, people, with_number: bool) -> str:
    t = _HI

    def amount(n: int) -> str:
        return f"{rupees_in_hindi(n, 'roman')}, Rs {format_inr(n)}"

    def name(value: str) -> str:
        if value not in spell_names:
            return value
        return t["spelled"].format(name=value, letters=spell(value))

    if kind is ActionKind.LOG_SPEND_EXCEPTION:
        body = t["exception"].format(
            amount=amount(fields.amount_inr),
            vendor=name(fields.vendor),
            reason=_clean(fields.justification),
            clause=fields.clause_id,
        )
    elif kind is ActionKind.FILE_COMPLIANCE_TICKET:
        body = t["ticket"].format(
            severity=fields.severity.capitalize(),
            category=fields.category.replace("_", " "),
            summary=_clean(fields.summary),
            clause=fields.clause_id,
        )
    else:
        body = t["approval"].format(
            approver=(people or {}).get(fields.approver_id, fields.approver_id),
            subject=_subject(fields.subject),
            amount=f", {amount(fields.amount_inr)}" if fields.amount_inr else "",
            clause=fields.clause_id,
        )
    return f"{body} {t['number' if with_number else 'voice']}"


# ------------------------------------------------------------------ what the agent says
# Short, for a shop floor: about 8 seconds. The card has every field; the confirm is bound to all
# of them. Amount and vendor (or approver) are always said, also after a correction.

_SAY = {
    "en": {
        "exception": "Spend exception: {amount}, {vendor}. Reason: {reason}. Clause {clause}.",
        "ticket": "{severity} severity {category} ticket: {summary}. Clause {clause}.",
        "approval": "Approval request to {approver}: {subject}{amount}. Clause {clause}.",
        "changed": "Changed to {what}.",
        "reason": " Reason: {reason}.",
        "spelled": "{name}, spelled {letters}",
        "voice": "Say confirm, or tell me what to change.",
        "number": "Say confirm and the number on your screen.",
    },
    "hi": {
        "exception": "Spend exception: {amount}, {vendor}। वजह: {reason}। Clause {clause}।",
        "ticket": "{severity} severity {category} ticket: {summary}। Clause {clause}।",
        "approval": "{approver} को approval request: {subject}{amount}। Clause {clause}।",
        "changed": "बदल दिया: {what}।",
        "reason": " वजह: {reason}।",
        "spelled": "{name}, spelling {letters}",
        "voice": "Confirm बोलिए, या बताइए क्या बदलना है।",
        "number": "Confirm और स्क्रीन वाला number बोलिए।",
    },
}
SPOKEN_WORDS = 10


def few_words(text: str, most: int = SPOKEN_WORDS) -> str:
    """The start of a reason or a summary: up to its first pause, at most ten words."""
    words: list[str] = []
    for part in re.split(r"(?<=[,;:.])\s+", _clean(text)):
        words += part.split()
        if len(words) >= 3:
            break
    return _clean(" ".join(words[:most]))


def _reworded(a: str, b: str) -> bool:
    """The same text in other words? The model rewrites a reason when it corrects an amount."""
    return difflib.SequenceMatcher(None, a.casefold(), b.casefold()).ratio() > 0.5


def speech_text(
    kind: ActionKind,
    fields: BaseModel,
    *,
    spell_names: frozenset[str] = frozenset(),
    people: dict[str, str] | None = None,
    ending: str = VOICE_ENDING,
    language: str = "en",
    changed_from: dict | None = None,
) -> str:
    """What the agent is told to say, word for word. Written here, never by the model.

    changed_from: the fields of the waiting action this one corrects. Then only the corrected
    version of the key facts is said, plus the reason if that is new.
    """
    t = _SAY["hi" if language == "hi" else "en"]
    rupees = (lambda n: rupees_in_hindi(n, "deva")) if language == "hi" else rupees_in_words
    end = t["number" if ending == NUMBER_ENDING else "voice"]

    def name(value: str) -> str:
        if value not in spell_names:
            return value
        return t["spelled"].format(name=value, letters=spell(value))

    if kind is ActionKind.LOG_SPEND_EXCEPTION:
        amount, vendor = rupees(fields.amount_inr), name(fields.vendor)
        reason = few_words(fields.justification)
        if changed_from:
            body = t["changed"].format(what=f"{amount}, {vendor}")
            if not _reworded(changed_from.get("justification", ""), fields.justification):
                body += t["reason"].format(reason=reason)
        else:
            body = t["exception"].format(
                amount=amount, vendor=vendor, reason=reason, clause=fields.clause_id
            )
    elif kind is ActionKind.FILE_COMPLIANCE_TICKET:
        body = t["ticket"].format(
            severity=fields.severity.capitalize(),
            category=fields.category.replace("_", " "),
            summary=few_words(fields.summary),
            clause=fields.clause_id,
        )
    else:
        who = (people or {}).get(fields.approver_id, fields.approver_id)
        body = t["approval"].format(
            approver=", ".join(who.split(", ")[:2]),  # the name and the short title
            subject=few_words(_subject(fields.subject)),
            amount=f", {rupees(fields.amount_inr)}" if fields.amount_inr else "",
            clause=fields.clause_id,
        )
    return f"{body} {end}"
