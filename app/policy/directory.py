"""Employees and vendors (synthetic), plus the policy rules the server enforces itself.

The model reads these through get_employee; the gate uses them to compute the risk tier, so the
model cannot talk an action into a lower tier.
"""

from __future__ import annotations

import difflib
import json
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path
from typing import Any

from app.config import ROOT
from app.gate.actions import ActionKind, SpendExceptionFields, Tier
from app.gate.gate import Escalation
from app.gate.numbers import format_inr

DATA_DIR = ROOT / "data"
MAX_EXCEPTIONS_PER_QUARTER = 2  # PRC-4.4
IST = timezone(timedelta(hours=5, minutes=30))


def quarter_of(ts: float) -> tuple[int, int]:
    """Calendar quarter (year, 0 to 3) of a timestamp, in India time."""
    t = datetime.fromtimestamp(ts, IST)
    return t.year, (t.month - 1) // 3


def exceptions_logged(records: Iterable[dict[str, Any]], employee_id: str, now: float) -> int:
    """Spend exceptions this employee logged in the current calendar quarter (PRC-4.4)."""
    quarter = quarter_of(now)
    return sum(
        1
        for r in records
        if r.get("employee_id") == employee_id
        and r.get("kind") == str(ActionKind.LOG_SPEND_EXCEPTION)
        and r.get("status") == "logged"
        and quarter_of(float(r.get("committed_at") or 0)) == quarter
    )


@dataclass(frozen=True)
class Directory:
    employees: dict[str, dict[str, Any]]
    vendors: dict[str, dict[str, Any]]  # keyed by canonical name
    # Counts this quarter's spend exceptions in the live register; set by with_store().
    logged_exceptions: Callable[[str], int] | None = field(default=None, compare=False, repr=False)

    def with_store(self, store: Any, clock: Callable[[], float] = time.time) -> Directory:
        """The same directory, with exception counts read from the action register, so PRC-4.4
        holds for exceptions logged today, not only for the figure in employees.json."""
        return replace(
            self, logged_exceptions=lambda eid: exceptions_logged(store.records(), eid, clock())
        )

    # ------------------------------------------------------------ employees

    def employee(self, employee_id: str) -> dict[str, Any] | None:
        emp = self.employees.get((employee_id or "").strip().upper())
        if not emp:
            return None
        emp = dict(emp)
        if self.logged_exceptions:
            # The larger of the HR figure and the register: a missing record never lowers it.
            emp["exceptions_used_this_quarter"] = max(
                emp.get("exceptions_used_this_quarter", 0), self.logged_exceptions(emp["id"])
            )
        return emp

    def chain(self, employee_id: str) -> list[dict[str, Any]]:
        """The employee's reporting line upwards, nearest first."""
        out, seen = [], set()
        emp = self.employee(employee_id)
        while emp and emp.get("manager_id") and emp["manager_id"] not in seen:
            seen.add(emp["manager_id"])
            emp = self.employee(emp["manager_id"])
            if emp:
                out.append(emp)
        return out

    def approver_for(self, employee_id: str, amount_inr: int) -> dict[str, Any] | None:
        """PRC-5.1: next approver up the line whose limit covers the amount (PRC-5.2: CFO above
        25 lakh)."""
        for boss in self.chain(employee_id):
            if amount_inr > 2_500_000 and boss["role"] != "cfo":
                continue
            if boss["approval_limit_inr"] >= amount_inr:
                return boss
        return None

    def employee_view(self, employee_id: str) -> dict[str, Any] | None:
        """What get_employee returns to the model."""
        emp = self.employee(employee_id)
        if not emp:
            return None
        return {
            **emp,
            "exceptions_left_this_quarter": max(
                0, MAX_EXCEPTIONS_PER_QUARTER - emp.get("exceptions_used_this_quarter", 0)
            ),
            "reporting_line": [
                {k: b[k] for k in ("id", "name", "title", "role", "approval_limit_inr")}
                for b in self.chain(employee_id)
            ],
        }

    # ------------------------------------------------------------ vendors

    def vendor(self, name: str) -> dict[str, Any] | None:
        if not name:
            return None
        key = {n.casefold(): n for n in self.vendors}
        exact = key.get(name.strip().casefold())
        if exact:
            return dict(self.vendors[exact])
        close = difflib.get_close_matches(name.strip().casefold(), list(key), n=1, cutoff=0.88)
        return dict(self.vendors[key[close[0]]]) if close else None

    def vendor_exact(self, name: str) -> dict[str, Any] | None:
        """Case-insensitive exact match only. Fuzzy matches are never used for decisions."""
        folded = (name or "").strip().casefold()
        for canonical, v in self.vendors.items():
            if canonical.casefold() == folded:
                return dict(v)
        return None

    def is_known_vendor(self, name: str) -> bool:
        """Approved vendor with an exact name match. Anything else is spelled at read-back."""
        v = self.vendor_exact(name)
        return bool(v and v["status"] == "approved")

    # ------------------------------------------------------------ who approves (policy, not model)

    def _by_role(self, role: str) -> dict[str, Any] | None:
        return next((dict(e) for e in self.employees.values() if e["role"] == role), None)

    def dpo(self) -> dict[str, Any] | None:
        return next(
            (dict(e) for e in self.employees.values() if "data protection" in e["title"].lower()),
            None,
        )

    def vendor_in(self, *texts: str) -> dict[str, Any] | None:
        """A vendor from the vendor master named in any of the texts (exact name, any case)."""
        joined = " ".join(t for t in texts if t).casefold()
        return next((dict(v) for n, v in self.vendors.items() if n.casefold() in joined), None)

    def route(
        self, employee_id: str, *, amount: int | None, vendor: dict | None, clause: str = ""
    ) -> tuple[dict[str, Any], str, str] | None:
        """Who must approve, under which clause, and why. None when policy does not say.

        Order: data transfers (DPO), high-risk vendor or above 25 lakh (CFO), spend exceptions
        used up (a director), otherwise the next approver up whose limit covers the amount.
        """
        clause = (clause or "").upper()
        emp = self.employee(employee_id)
        if clause in ("DSH-2.3", "DSH-5.2"):
            dpo = self.dpo()
            return (dpo, clause, "it needs the Data Protection Officer's approval") if dpo else None
        cfo = self._by_role("cfo")
        if vendor and vendor.get("risk") == "high" and cfo:
            return cfo, "PRC-3.4", f"{vendor['name']} is a high-risk vendor"
        if amount and amount > 2_500_000 and cfo:
            return cfo, "PRC-5.2", "it is above 25 lakh"
        if not emp or not amount:
            return None
        used = emp.get("exceptions_used_this_quarter", 0)
        if amount <= emp["exception_ceiling_inr"] and used >= MAX_EXCEPTIONS_PER_QUARTER:
            director = next(
                (b for b in self.chain(employee_id) if b["role"] in ("director", "cfo")), None
            )
            if director:
                return director, "PRC-4.4", "both spend exceptions this quarter are used"
        boss = self.approver_for(employee_id, amount)
        if boss:
            ceiling, own = emp["exception_ceiling_inr"], emp["approval_limit_inr"]
            if amount > ceiling:
                why = f"it is above the exception ceiling of Rs {format_inr(ceiling)}"
            elif amount > own:
                why = f"it is above the requester's own limit of Rs {format_inr(own)}"
            else:
                why = "the requester asked for an approval"
            return boss, "PRC-5.1", why
        return None

    def reason_for(self, employee_id: str, fields: dict[str, Any]) -> str:
        """Why an approval request goes to an approver, written by the server for the approver
        page. A model is never asked for it: a wrong reason would mislead the approver."""
        vendor = self.vendor_in(str(fields.get("subject", "")), str(fields.get("summary", "")))
        found = self.route(
            employee_id,
            amount=fields.get("amount_inr"),
            vendor=vendor,
            clause=str(fields.get("clause_id", "")),
        )
        if not found:
            return f"Clause {fields.get('clause_id')} sends this to an approver."
        _boss, clause, why = found
        return f"{why[:1].upper()}{why[1:]} (clause {clause})."

    def escalation_note(self, employee_id: str, kind: Any, fields: Any) -> Escalation | None:
        """For a spend exception the user cannot confirm: why, under which clause, and who."""

        def card(boss, clause: str, why: str) -> str:
            who = f" {boss['name']}, {boss['title'].split(',')[0]}, can approve it." if boss else ""
            return f"{why[:1].upper()}{why[1:]} (clause {clause}). Nothing was saved.{who}"

        if str(kind) != "log_spend_exception":
            return None
        vendor = self.vendor_exact(getattr(fields, "vendor", ""))
        if vendor and vendor["status"] != "approved":
            boss = self.approver_for(employee_id, fields.amount_inr)
            who = (
                f" The approver is {boss['name']}, {boss['title']} (id {boss['id']})."
                if boss
                else ""
            )
            why = "the vendor is not on the approved list"
            return Escalation(f"Reason: {why} (clause PRC-4.3).{who}", card(boss, "PRC-4.3", why))
        found = self.route(
            employee_id, amount=fields.amount_inr, vendor=vendor or None, clause=fields.clause_id
        )
        if not found:
            return None
        boss, clause, why = found
        return Escalation(
            f"Reason: {why} (clause {clause}). The approver is {boss['name']}, {boss['title']} "
            f"(id {boss['id']}). Use that id and clause in request_approval.",
            card(boss, clause, why),
        )

    # ------------------------------------------------------------ field defaults

    def complete_fields(
        self, action: str, fields: dict[str, Any], employee_id: str | None = None
    ) -> dict[str, Any]:
        """Fill fields the server can know for sure, so the user is not asked for them.

        Spend category comes from the vendor master; a ticket's category comes from the policy
        of the clause it cites (DSH: data sharing, PRC: procurement, TRV: travel). Severity
        defaults to medium unless the model set it; it is read back, so the user can change it.
        An approval request without a summary reuses its subject, and its approver and clause are
        set from policy (see route): the model cannot pick a softer approver. Nothing here touches
        amounts or vendors.
        """
        out = dict(fields)
        if action == "log_spend_exception" and not out.get("category"):
            vendor = self.vendor_exact(out.get("vendor", ""))
            out["category"] = vendor["category"] if vendor else "general"
        if action == "file_compliance_ticket":
            prefix = str(out.get("clause_id", "")).split("-")[0].upper()
            if not out.get("category"):
                out["category"] = {
                    "DSH": "data_sharing",
                    "PRC": "procurement",
                    "TRV": "travel",
                }.get(prefix, "other")
            out.setdefault("severity", "medium")
        if action == "request_approval" and out.get("subject") and not out.get("summary"):
            out["summary"] = out["subject"]  # the model's own words; the summariser adds detail
        if action == "request_approval" and employee_id:
            # The approver comes from policy and the reporting line, never from the model.
            vendor = self.vendor_in(str(out.get("subject", "")), str(out.get("summary", "")))
            found = self.route(
                employee_id,
                amount=out.get("amount_inr"),
                vendor=vendor,
                clause=str(out.get("clause_id", "")),
            )
            if found:
                boss, clause, _why = found
                out["approver_id"] = boss["id"]
                out["clause_id"] = clause
        return out

    # ------------------------------------------------------------ server-side tier rule

    def tier_rule(self, kind: ActionKind, fields: Any, employee: dict[str, Any] | None) -> Tier:
        """Risk tier from policy, computed on the server (PRC-3.4, 4.1, 4.3, 4.4)."""
        if kind is ActionKind.REQUEST_APPROVAL:
            return Tier.HIGH
        if kind is ActionKind.FILE_COMPLIANCE_TICKET:
            return Tier.MEDIUM
        f: SpendExceptionFields = fields
        if not employee:
            return Tier.HIGH
        vendor = self.vendor_exact(f.vendor)
        if not vendor or vendor["status"] != "approved" or vendor["risk"] == "high":
            return Tier.HIGH  # PRC-4.3 unapproved vendor, PRC-3.4 high-risk vendor
        if f.amount_inr > employee["exception_ceiling_inr"]:
            return Tier.HIGH  # PRC-4.1 / 5.1
        if employee.get("exceptions_used_this_quarter", 0) >= MAX_EXCEPTIONS_PER_QUARTER:
            return Tier.HIGH  # PRC-4.4
        return Tier.MEDIUM


def _load(path: Path, key: str) -> list[dict[str, Any]]:
    return json.loads(path.read_text(encoding="utf-8"))[key]


@lru_cache(maxsize=1)
def load_directory(data_dir: Path = DATA_DIR) -> Directory:
    employees = {e["id"]: e for e in _load(data_dir / "employees.json", "employees")}
    vendors = {v["name"]: v for v in _load(data_dir / "vendors.json", "vendors")}
    return Directory(employees=employees, vendors=vendors)
