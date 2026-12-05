"""Employees and vendors (synthetic), plus the policy rules the server enforces itself.

The model reads these through get_employee; the gate uses them to compute the risk tier, so the
model cannot talk an action into a lower tier.
"""

from __future__ import annotations

import difflib
import json
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

from app.config import ROOT
from app.gate.actions import ActionKind, SpendExceptionFields, Tier

DATA_DIR = ROOT / "data"
MAX_EXCEPTIONS_PER_QUARTER = 2  # PRC-4.4


@dataclass(frozen=True)
class Directory:
    employees: dict[str, dict[str, Any]]
    vendors: dict[str, dict[str, Any]]  # keyed by canonical name

    # ------------------------------------------------------------ employees

    def employee(self, employee_id: str) -> dict[str, Any] | None:
        emp = self.employees.get((employee_id or "").strip().upper())
        return dict(emp) if emp else None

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

    # ------------------------------------------------------------ field defaults

    def complete_fields(self, action: str, fields: dict[str, Any]) -> dict[str, Any]:
        """Fill fields the server can know for sure, so the user is not asked for them.

        Spend category comes from the vendor master; a ticket's category comes from the policy
        of the clause it cites (DSH: data sharing, PRC: procurement, TRV: travel). Severity
        defaults to medium unless the model set it; it is read back, so the user can change it.
        An approval request without a summary reuses its subject. Nothing here touches amounts,
        vendors or approvers.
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
