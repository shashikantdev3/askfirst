"""Demo workspaces: each browser gets its own register, so visitors never see or change each
other's records, and everyone gets the same starting point (the seed data).

The browser makes a random 128-bit id, keeps it, and sends it as the X-Workspace header (and in
the first WebSocket message). Everything the gate reads or writes for that visitor lives under
that id: pending actions, records, reference counters, the exception count for PRC-4.4 and the
gate log on the page. Requests without an id, and Gemini Enterprise, use the shared workspace.

This is isolation for a public demo, not tenant security: a real deployment has one register per
company and signs people in with the company's identity provider.
"""

from __future__ import annotations

import hashlib
import re
import threading
import time
from collections import OrderedDict, deque
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from app.gate import ConfirmationGate
from app.policy.directory import Directory
from app.store.seed import reset_and_seed

SHARED = "enterprise"
_ID = re.compile(r"[0-9a-f]{32}")
MAX_WORKSPACES = 300  # kept in memory; on Firestore an evicted one is simply read again


def workspace_id(raw: str | None) -> str:
    value = (raw or "").strip().lower()
    if value in ("", SHARED):
        return SHARED
    if _ID.fullmatch(value):
        return value
    raise ValueError("bad workspace id")


class WorkspaceAudit:
    """The page's gate log for one workspace; every row also goes to the shared audit sink."""

    def __init__(self, sink: Any, ws_id: str, keep: int = 500) -> None:
        self.sink = sink
        # The id works like a key to the workspace, so the audit trail gets a short hash of it.
        self.tag = ws_id if ws_id == SHARED else hashlib.sha256(ws_id.encode()).hexdigest()[:12]
        self.recent: deque[dict[str, Any]] = deque(maxlen=keep)

    def append(self, row: dict[str, Any]) -> None:
        self.recent.append(dict(row))
        self.sink.append({**row, "workspace": self.tag})

    def rows(self) -> list[dict[str, Any]]:
        return [dict(r) for r in self.recent]

    def reset(self) -> None:
        self.recent.clear()  # the sink keeps its history: it is the audit trail


@dataclass
class Workspace:
    id: str
    store: Any
    audit: WorkspaceAudit
    directory: Directory
    gate: ConfirmationGate
    sessions: int = 0  # live sessions using it; never evicted while in use

    @property
    def shared(self) -> bool:
        return self.id == SHARED

    def reset(self) -> int:
        return reset_and_seed(self.store, self.audit)


class Workspaces:
    def __init__(
        self,
        *,
        directory: Directory,
        audit: Any,
        make_store: Callable[[str], Any],
        ttl_seconds: float,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._directory, self._sink, self._make_store = directory, audit, make_store
        self._ttl, self._clock = ttl_seconds, clock
        self._open: OrderedDict[str, Workspace] = OrderedDict()
        self._lock = threading.RLock()

    def _build(self, ws_id: str, store: Any) -> Workspace:
        directory = self._directory.with_store(store)
        audit = WorkspaceAudit(self._sink, ws_id)
        gate = ConfirmationGate(
            store,
            audit,
            get_employee=directory.employee,
            tier_rule=directory.tier_rule,
            known_names=directory.is_known_vendor,
            escalation_note=directory.escalation_note,
            ttl_seconds=self._ttl,
            clock=self._clock,
        )
        return Workspace(ws_id, store, audit, directory, gate)

    def add_shared(self, store: Any, seed: bool) -> Workspace:
        ws = self._build(SHARED, store)
        if seed:
            ws.reset()
        self._open[SHARED] = ws
        return ws

    def get(self, raw_id: str | None) -> Workspace:
        ws_id = workspace_id(raw_id)
        with self._lock:
            if ws_id in self._open:
                self._open.move_to_end(ws_id)
                return self._open[ws_id]
            ws = self._build(ws_id, self._make_store(ws_id))
            if not ws.store.records():  # first visit: start from the seed data
                ws.reset()
            self._open[ws_id] = ws
            self._evict()
            return ws

    def _evict(self) -> None:
        for ws_id in list(self._open):
            if len(self._open) <= MAX_WORKSPACES:
                return
            ws = self._open[ws_id]
            if not ws.shared and not ws.sessions:
                del self._open[ws_id]

    def find_pending(self, action_id: str, raw_id: str | None) -> tuple[Workspace, Any] | None:
        """The action in the caller's own workspace, or one prepared in Gemini Enterprise, whose
        confirm link opens in any browser."""
        for ws in (self.get(raw_id), self.get(SHARED)):
            pending = ws.store.get_pending(action_id)
            if pending:
                return ws, pending
        return None
