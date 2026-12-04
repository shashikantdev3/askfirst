"""ActionStore over a small document-database interface.

DocStore holds the logic (states, idempotent commit, reference counters). It runs on Firestore in
the cloud (FirestoreDB) and on MemoryDB in tests, so the commit-once logic that ships is the logic
the tests exercise. The commit runs in one transaction: read pending, read counter, write record,
write counter, mark pending committed.
"""

from __future__ import annotations

import copy
import threading
from collections.abc import Callable
from dataclasses import replace
from typing import Any, Protocol, TypeVar

from app.gate.actions import ActionKind
from app.gate.store import (
    REFERENCE_PREFIX,
    PendingAction,
    PendingState,
    pending_from_dict,
)

T = TypeVar("T")

PENDING, RECORDS, COUNTERS = "pending", "records", "counters"


class Txn(Protocol):
    def get(self, coll: str, doc_id: str) -> dict[str, Any] | None: ...
    def set(self, coll: str, doc_id: str, data: dict[str, Any]) -> None: ...


class DocDB(Protocol):
    def get(self, coll: str, doc_id: str) -> dict[str, Any] | None: ...
    def set(self, coll: str, doc_id: str, data: dict[str, Any]) -> None: ...
    def where(self, coll: str, field: str, value: Any) -> list[dict[str, Any]]: ...
    def all(self, coll: str) -> list[dict[str, Any]]: ...
    def transaction(self, fn: Callable[[Txn], T]) -> T: ...
    def clear(self, coll: str) -> None: ...


class MemoryDB:
    """In-memory DocDB with serialised transactions. Same semantics the store relies on."""

    def __init__(self) -> None:
        self._data: dict[str, dict[str, dict[str, Any]]] = {}
        self._lock = threading.RLock()

    def get(self, coll, doc_id):
        with self._lock:
            doc = self._data.get(coll, {}).get(doc_id)
            return copy.deepcopy(doc) if doc is not None else None

    def set(self, coll, doc_id, data):
        with self._lock:
            self._data.setdefault(coll, {})[doc_id] = copy.deepcopy(data)

    def where(self, coll, field, value):
        with self._lock:
            return [
                copy.deepcopy(d) for d in self._data.get(coll, {}).values() if d.get(field) == value
            ]

    def all(self, coll):
        with self._lock:
            return [copy.deepcopy(d) for d in self._data.get(coll, {}).values()]

    def transaction(self, fn):
        with self._lock:
            return fn(self)

    def clear(self, coll):
        with self._lock:
            self._data.pop(coll, None)


class DocStore:
    def __init__(self, db: DocDB, prefix: str = "askfirst_") -> None:
        self.db = db
        self.c_pending = prefix + PENDING
        self.c_records = prefix + RECORDS
        self.c_counters = prefix + COUNTERS
        self.commit_writes = 0

    # pending ------------------------------------------------------------------

    def save_pending(self, pending: PendingAction) -> None:
        self.db.set(self.c_pending, pending.action_id, pending.to_dict())

    def get_pending(self, action_id: str) -> PendingAction | None:
        d = self.db.get(self.c_pending, action_id)
        return pending_from_dict(d) if d else None

    def open_pending(self, session_id: str) -> PendingAction | None:
        rows = [
            pending_from_dict(d) for d in self.db.where(self.c_pending, "session_id", session_id)
        ]
        open_ = [p for p in rows if p.state.is_open]
        return max(open_, key=lambda p: p.created_at) if open_ else None

    def set_state(self, action_id: str, state: PendingState, **changes: Any) -> PendingAction:
        def txn(t: Txn) -> PendingAction:
            current = pending_from_dict(t.get(self.c_pending, action_id))
            updated = replace(current, state=state, **changes)
            t.set(self.c_pending, action_id, updated.to_dict())
            return updated

        return self.db.transaction(txn)

    # commit -------------------------------------------------------------------

    def commit_once(
        self, action_id: str, make_record: Callable[[str], dict[str, Any]]
    ) -> tuple[str, bool]:
        def txn(t: Txn) -> tuple[str, bool]:
            pending = pending_from_dict(t.get(self.c_pending, action_id))
            if pending.state is PendingState.COMMITTED and pending.reference:
                return pending.reference, False
            if not pending.state.is_open:
                raise ValueError(f"action {action_id} is {pending.state}, cannot commit")
            prefix = REFERENCE_PREFIX[pending.kind]
            counter = (t.get(self.c_counters, prefix) or {}).get("value", 0) + 1
            reference = f"{prefix}-{counter:04d}"
            t.set(self.c_counters, prefix, {"value": counter})
            t.set(self.c_records, reference, make_record(reference))
            t.set(
                self.c_pending,
                action_id,
                replace(pending, state=PendingState.COMMITTED, reference=reference).to_dict(),
            )
            return reference, True

        reference, created = self.db.transaction(txn)
        if created:
            self.commit_writes += 1
        return reference, created

    # records ------------------------------------------------------------------

    def get_record(self, reference: str) -> dict[str, Any] | None:
        return self.db.get(self.c_records, reference)

    def update_record(self, reference: str, **changes: Any) -> dict[str, Any]:
        def txn(t: Txn) -> dict[str, Any]:
            rec = t.get(self.c_records, reference)
            rec.update(changes)
            t.set(self.c_records, reference, rec)
            return rec

        return self.db.transaction(txn)

    def records(self, kind: ActionKind | None = None) -> list[dict[str, Any]]:
        rows = self.db.all(self.c_records)
        return [r for r in rows if kind is None or r["kind"] == str(kind)]

    def put_record(self, record: dict[str, Any]) -> None:
        prefix, _, number = record["reference"].partition("-")

        def txn(t: Txn) -> None:
            current = (t.get(self.c_counters, prefix) or {}).get("value", 0)
            t.set(self.c_counters, prefix, {"value": max(current, int(number))})
            t.set(self.c_records, record["reference"], record)

        self.db.transaction(txn)

    def reset(self) -> None:
        for coll in (self.c_pending, self.c_records, self.c_counters):
            self.db.clear(coll)
        self.commit_writes = 0
