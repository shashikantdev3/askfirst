"""The tools the model can call. This list is the whole surface the model has.

There is deliberately no confirm, commit, approve or cancel tool. ADK wraps these same functions
in app/agent.py; the gate tests use this registry directly, so no model is needed.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from app.gate.actions import spoken
from app.gate.gate import ConfirmationGate, GateResult
from app.policy.facts import facts_for

MODEL_TOOL_NAMES = ("search_policy", "get_employee", "propose_action")


class UnknownTool(Exception):
    pass


@dataclass
class SessionContext:
    session_id: str
    employee_id: str


@dataclass
class ToolBox:
    gate: ConfirmationGate
    search: Callable[[str], list[dict[str, Any]]]
    lookup_employee: Callable[[str], dict[str, Any] | None]

    def search_policy(self, ctx: SessionContext, query: str) -> dict[str, Any]:
        clauses = self.search(query)
        return {
            "clauses": clauses,
            # Facts these rules depend on. Ask for any the user has not given; never guess.
            "facts_needed": facts_for(c["clause_id"] for c in clauses[:3]),
        }

    def get_employee(self, ctx: SessionContext, employee_id: str | None = None) -> dict[str, Any]:
        emp = self.lookup_employee(employee_id or ctx.employee_id)
        return {"employee": emp} if emp else {"error": "no such employee"}

    def propose_action(
        self, ctx: SessionContext, action: str, fields: dict[str, Any]
    ) -> dict[str, Any]:
        result: GateResult = self.gate.propose(ctx.session_id, ctx.employee_id, action, fields)
        return {
            "status": str(result.outcome),
            "action_id": result.action_id,
            "instruction": result.message,
            "read_back": spoken(result.read_back),
            "errors": result.errors,
        }

    def dispatch(self, ctx: SessionContext, name: str, args: dict[str, Any]) -> dict[str, Any]:
        if name not in MODEL_TOOL_NAMES:
            raise UnknownTool(name)
        return getattr(self, name)(ctx, **args)
