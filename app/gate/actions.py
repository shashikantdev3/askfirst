"""The three actions, their fields, their risk tier, and the read-back text.

Field schemas forbid unknown keys, so a model cannot smuggle in "confirmed": true or a status.
The tier is computed here from the fields, never taken from the model.
"""

from __future__ import annotations

import hashlib
import json
import re
from enum import StrEnum
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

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
TYPED_ENDING = "Press Confirm on the AskFirst page to go ahead, or tell me what to change."


def read_back(
    kind: ActionKind,
    fields: BaseModel,
    *,
    spell_names: frozenset[str] = frozenset(),
    people: dict[str, str] | None = None,
) -> str:
    """Server-written read-back. The agent is told to speak it word for word.

    Amounts are given in words and digits. Any name in spell_names (for example a vendor that is
    not in the vendor master) is also spelled letter by letter.
    """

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
    return f"{body} {VOICE_ENDING}"


_DIGITS = re.compile(r", [0-9][0-9,]* rupees")


def spoken(read_back_text: str | None) -> str | None:
    """The read-back for speech: amounts once, in words. The card on screen keeps the digits."""
    return _DIGITS.sub("", read_back_text) if read_back_text else read_back_text
