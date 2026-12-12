"""Action store: pending actions and committed records.

The in-memory store is used by tests, CI and offline demos. A Firestore store with the same
interface lives in app/store/firestore.py. Commit is atomic and idempotent by action id.
"""

from __future__ import annotations

import copy
import threading
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from enum import StrEnum
from typing import Any, Protocol

from app.gate.actions import ActionKind, Tier


class PendingState(StrEnum):
    PROPOSED = "proposed"  # stored, read-back not yet delivered
    READ_BACK = "read_back"  # read-back delivered, waiting for the user
    COMMITTED = "committed"
    CANCELLED = "cancelled"
    EXPIRED = "expired"
    REPLACED = "replaced"  # fields changed: a new pending action took its place

    @property
    def is_open(self) -> bool:
        return self in (PendingState.PROPOSED, PendingState.READ_BACK)


@dataclass(frozen=True)
class PendingAction:
    action_id: str
    session_id: str
    employee_id: str
    kind: ActionKind
    fields: dict[str, Any]
    fields_hash: str
    tier: Tier
    read_back: str
    created_at: float
    expires_at: float
    state: PendingState = PendingState.PROPOSED
    reasks: int = 0
    reference: str | None = None
    # The number step-up. screen_number is shown only on the user's card: see public_dict().
    number_required: bool = False
    screen_number: str | None = None
    number_tries: int = 0
    voice_off: bool = False  # too many wrong numbers: only the button confirms this action
    language: str = "en"
    speech: str | None = None  # the read-back as the agent says it; read_back is the card's text

    def to_dict(self) -> dict[str, Any]:
        d = self.__dict__.copy()
        d["kind"] = str(self.kind)
        d["tier"] = str(self.tier)
        d["state"] = str(self.state)
        return d

    def public_dict(self) -> dict[str, Any]:
        """Everything except the number on the screen. Use this for anything that is not the
        store or the user's own card."""
        d = self.to_dict()
        d.pop("screen_number")
        return d


class ActionStore(Protocol):
    def save_pending(self, pending: PendingAction) -> None: ...
    def get_pending(self, action_id: str) -> PendingAction | None: ...
    def open_pending(self, session_id: str) -> PendingAction | None: ...
    def set_state(self, action_id: str, state: PendingState, **changes: Any) -> PendingAction: ...
    def commit_once(
        self, action_id: str, make_record: Callable[[str], dict[str, Any]]
    ) -> tuple[str, bool]: ...
    def get_record(self, reference: str) -> dict[str, Any] | None: ...
    def update_record(self, reference: str, **changes: Any) -> dict[str, Any]: ...
    def records(self, kind: ActionKind | None = None) -> list[dict[str, Any]]: ...
    def put_record(self, record: dict[str, Any]) -> None: ...
    def reset(self) -> None: ...


class AuditSink(Protocol):
    def append(self, row: dict[str, Any]) -> None: ...
    def rows(self) -> list[dict[str, Any]]: ...
    def reset(self) -> None: ...


REFERENCE_PREFIX = {
    ActionKind.LOG_SPEND_EXCEPTION: "SE",
    ActionKind.FILE_COMPLIANCE_TICKET: "CT",
    ActionKind.REQUEST_APPROVAL: "AR",
}


@dataclass
class MemoryStore:
    _pending: dict[str, PendingAction] = field(default_factory=dict)
    _records: dict[str, dict[str, Any]] = field(default_factory=dict)
    _counters: dict[str, int] = field(default_factory=lambda: defaultdict(int))
    _lock: threading.RLock = field(default_factory=threading.RLock)
    commit_writes: int = 0  # number of records actually written; used by idempotency tests

    def save_pending(self, pending: PendingAction) -> None:
        with self._lock:
            self._pending[pending.action_id] = pending

    def get_pending(self, action_id: str) -> PendingAction | None:
        with self._lock:
            return self._pending.get(action_id)

    def open_pending(self, session_id: str) -> PendingAction | None:
        with self._lock:
            open_ = [
                p for p in self._pending.values() if p.session_id == session_id and p.state.is_open
            ]
            return max(open_, key=lambda p: p.created_at) if open_ else None

    def set_state(self, action_id: str, state: PendingState, **changes: Any) -> PendingAction:
        with self._lock:
            updated = replace(self._pending[action_id], state=state, **changes)
            self._pending[action_id] = updated
            return updated

    def commit_once(
        self, action_id: str, make_record: Callable[[str], dict[str, Any]]
    ) -> tuple[str, bool]:
        with self._lock:
            pending = self._pending[action_id]
            if pending.state is PendingState.COMMITTED and pending.reference:
                return pending.reference, False
            if not pending.state.is_open:
                raise ValueError(f"action {action_id} is {pending.state}, cannot commit")
            prefix = REFERENCE_PREFIX[pending.kind]
            self._counters[prefix] += 1
            reference = f"{prefix}-{self._counters[prefix]:04d}"
            record = make_record(reference)
            self._records[reference] = copy.deepcopy(record)
            self.commit_writes += 1
            self._pending[action_id] = replace(
                pending, state=PendingState.COMMITTED, reference=reference
            )
            return reference, True

    def get_record(self, reference: str) -> dict[str, Any] | None:
        with self._lock:
            rec = self._records.get(reference)
            return copy.deepcopy(rec) if rec else None

    def update_record(self, reference: str, **changes: Any) -> dict[str, Any]:
        with self._lock:
            self._records[reference].update(changes)
            return copy.deepcopy(self._records[reference])

    def records(self, kind: ActionKind | None = None) -> list[dict[str, Any]]:
        with self._lock:
            return [
                copy.deepcopy(r)
                for r in self._records.values()
                if kind is None or r["kind"] == str(kind)
            ]

    def put_record(self, record: dict[str, Any]) -> None:
        """Seed data only. Moves the reference counter past the seeded number."""
        with self._lock:
            prefix, _, number = record["reference"].partition("-")
            self._records[record["reference"]] = copy.deepcopy(record)
            self._counters[prefix] = max(self._counters[prefix], int(number))

    def reset(self) -> None:
        with self._lock:
            self._pending.clear()
            self._records.clear()
            self._counters.clear()
            self.commit_writes = 0


@dataclass
class MemoryAudit:
    _rows: list[dict[str, Any]] = field(default_factory=list)
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def append(self, row: dict[str, Any]) -> None:
        with self._lock:
            self._rows.append(dict(row))

    def rows(self) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(r) for r in self._rows]

    def reset(self) -> None:
        with self._lock:
            self._rows.clear()


def pending_from_dict(d: dict[str, Any]) -> PendingAction:
    return PendingAction(
        **{
            **d,
            "kind": ActionKind(d["kind"]),
            "tier": Tier(d["tier"]),
            "state": PendingState(d["state"]),
        }
    )
