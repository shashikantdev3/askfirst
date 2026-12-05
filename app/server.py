"""FastAPI app: the voice page, the WebSocket session, the approver page and a small read API.

    uv run uvicorn app.server:app --reload            # offline, fake model (default)
    ASKFIRST_MODEL=live uv run uvicorn app.server:app  # Gemini Live on Vertex AI (paid)

Demo guards: an access code (ASKFIRST_DEMO_CODE), a per-session time limit and a global sessions
per hour limit, so a public link cannot burn the cloud credit.
"""

from __future__ import annotations

import asyncio
import contextlib
import hmac
import json
import logging
import os
import time
import uuid
from collections import deque
from dataclasses import dataclass, field
from typing import Any

from fastapi import FastAPI, HTTPException, Query, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from app.agents.summariser import TemplateSummariser, build_case
from app.config import ROOT, Settings, load_settings
from app.gate import ConfirmationGate, MemoryAudit, MemoryStore
from app.gate.actions import ActionKind
from app.live.link import LinkFactory
from app.live.session import LiveSession
from app.policy.agent_search import make_index
from app.policy.corpus import clause_by_id
from app.policy.directory import Directory, load_directory
from app.policy.search import ClauseIndex
from app.store.seed import reset_and_seed

log = logging.getLogger("askfirst")
WEB = ROOT / "web"
BUSY_MESSAGE = (
    "The live demo is limited to keep costs low. Please try again in a few minutes, "
    "or watch the video."
)
SESSION_GRACE_SECONDS = 90  # at most this long past the limit, to finish a turn


@dataclass
class Runtime:
    settings: Settings
    directory: Directory
    store: Any
    audit: Any
    gate: ConfirmationGate
    index: ClauseIndex
    link_factory: LinkFactory
    model_mode: str
    summariser: Any = None
    session_starts: deque = field(default_factory=deque)
    active: dict[str, LiveSession] = field(default_factory=dict)
    background: set = field(default_factory=set)

    def case_for(self, record: dict[str, Any]) -> dict[str, Any]:
        clauses = clause_by_id()
        cited = [clauses[c].to_dict() for c in [record["fields"].get("clause_id")] if c in clauses]
        text = json.dumps(record["fields"]).lower()
        names = [v for v in self.directory.vendors if v.lower() in text]
        vendor = self.directory.vendor_exact(names[0]) if names else None
        return build_case(record, self.directory.employee(record["employee_id"]), cited, vendor)

    async def after_commit(self, record: dict[str, Any]) -> None:
        """Approval requests get a summary: the template at once, then the summariser agent."""
        if record.get("kind") != "request_approval":
            return
        case = self.case_for(record)
        quick = await TemplateSummariser().summarise(case)
        self.store.update_record(record["reference"], summary=quick, summary_by="template")
        if self.summariser is None:
            return

        async def better() -> None:
            try:
                text = await self.summariser.summarise(case)
                self.store.update_record(
                    record["reference"], summary=text, summary_by=self.summariser.name
                )
            except Exception:
                log.exception("case summariser failed; template summary kept")

        task = asyncio.create_task(better())
        self.background.add(task)
        task.add_done_callback(self.background.discard)

    # ------------------------------------------------------------ demo approver auth
    # The approver page signs in with the demo code and gets a token bound to one approver id;
    # listing and deciding need that token, not an id typed into the URL. Demo auth only: in a
    # real deployment the approver is the person signed in with the company's identity provider.

    def _approver_key(self) -> bytes:
        secret = os.environ.get("ASKFIRST_APPROVER_SECRET") or (
            f"{self.settings.demo_access_code}:{self.settings.project}:askfirst-approver"
        )
        return secret.encode()

    def approver_token(self, approver_id: str) -> str:
        sig = hmac.new(self._approver_key(), approver_id.encode(), "sha256").hexdigest()[:32]
        return f"{approver_id}.{sig}"

    def approver_from_token(self, token: str | None) -> str | None:
        approver_id, _, _sig = (token or "").partition(".")
        if approver_id and hmac.compare_digest(self.approver_token(approver_id), token or ""):
            return approver_id
        return None

    def check_code(self, code: str | None) -> bool:
        expected = self.settings.demo_access_code
        return not expected or hmac.compare_digest((code or "").encode(), expected.encode())

    def allow_new_session(self, now: float) -> bool:
        while self.session_starts and now - self.session_starts[0] > 3600:
            self.session_starts.popleft()
        if len(self.session_starts) >= self.settings.max_sessions_per_hour:
            return False
        self.session_starts.append(now)
        return True


def build_runtime(
    settings: Settings | None = None,
    link_factory: LinkFactory | None = None,
    model_mode: str | None = None,
    store: Any = None,
    audit: Any = None,
) -> Runtime:
    settings = settings or load_settings()
    seed = store is None and settings.store == "memory"
    store = store if store is not None else make_store(settings)
    directory = load_directory().with_store(store)
    audit = audit if audit is not None else make_audit(settings)
    gate = ConfirmationGate(
        store,
        audit,
        get_employee=directory.employee,
        tier_rule=directory.tier_rule,
        known_names=directory.is_known_vendor,
        escalation_note=directory.escalation_note,
        ttl_seconds=settings.pending_ttl_seconds,
    )
    mode = model_mode or os.environ.get("ASKFIRST_MODEL", "fake")
    if link_factory is None:
        if mode == "live":
            from app.live.adk_link import adk_link_factory

            link_factory = adk_link_factory(settings)
        else:
            from app.live.fake import fake_link_factory

            link_factory = fake_link_factory("selfconfirm" if mode == "selfconfirm" else "rules")
    summariser = None
    if mode == "live" and settings.text_model:
        from app.agents.summariser import GeminiSummariser

        summariser = GeminiSummariser(settings.text_model, settings.text_location)
    if seed:
        reset_and_seed(store)
    return Runtime(
        settings,
        directory,
        store,
        audit,
        gate,
        make_index(settings),
        link_factory,
        mode,
        summariser,
    )


def make_store(settings: Settings):
    if settings.store == "firestore":
        from app.store.cloud import FirestoreDB
        from app.store.docstore import DocStore

        return DocStore(FirestoreDB(project=settings.project))
    return MemoryStore()


def make_audit(settings: Settings):
    if settings.audit == "bigquery":
        from app.store.cloud import BigQueryAudit

        audit = BigQueryAudit(
            settings.project, settings.bigquery_dataset, location=settings.live_location
        )
        audit.ensure_table()
        return audit
    return MemoryAudit()


class Decision(BaseModel):
    token: str
    approve: bool


class ApproverSignIn(BaseModel):
    approver_id: str
    code: str = ""


class ButtonConfirm(BaseModel):
    fields_hash: str = ""
    code: str = ""


class CodeOnly(BaseModel):
    code: str = ""


def create_app(runtime: Runtime | None = None) -> FastAPI:
    rt = runtime or build_runtime()
    app = FastAPI(title="AskFirst", docs_url=None, redoc_url=None)
    app.state.rt = rt

    @app.middleware("http")
    async def no_stale_pages(request, call_next):
        response = await call_next(request)
        # Revalidate pages and scripts every time, so a redeploy never leaves a stale client.
        response.headers["Cache-Control"] = "no-cache"
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    # ------------------------------------------------------------------ pages

    @app.get("/")
    async def index():
        return FileResponse(WEB / "index.html")

    @app.get("/approver")
    async def approver_page():
        return FileResponse(WEB / "approver.html")

    @app.get("/confirm/{action_id}")
    async def confirm_page(action_id: str):
        """Hand-off from a text channel (Gemini Enterprise): typed text cannot confirm, so the
        user presses Confirm here. Same gate as the voice app's button."""
        return FileResponse(WEB / "confirm.html")

    @app.get("/api/pending/{action_id}")
    async def pending_card(action_id: str, code: str = ""):
        if not rt.check_code(code):
            raise HTTPException(403, "access code required")
        p = rt.store.get_pending(action_id)
        if not p:
            raise HTTPException(404, "no such action")
        card = p.to_dict()
        card["seconds_left"] = max(0, round(p.expires_at - rt.gate.clock()))
        if p.reference:
            card["record"] = rt.store.get_record(p.reference)
        return card

    @app.post("/api/pending/{action_id}/confirm")
    async def pending_confirm(action_id: str, body: ButtonConfirm):
        if not rt.check_code(body.code):
            raise HTTPException(403, "access code required")
        p = rt.store.get_pending(action_id)
        if not p:
            raise HTTPException(404, "no such action")
        result = rt.gate.on_button_confirm(p.session_id, action_id, body.fields_hash)
        if result.committed:
            await rt.after_commit(rt.store.get_record(result.reference))
        return {
            "outcome": str(result.outcome),
            "message": result.message,
            "reference": result.reference,
        }

    @app.post("/api/pending/{action_id}/cancel")
    async def pending_cancel(action_id: str, body: CodeOnly):
        if not rt.check_code(body.code):
            raise HTTPException(403, "access code required")
        p = rt.store.get_pending(action_id)
        if not p:
            raise HTTPException(404, "no such action")
        result = rt.gate.on_button_cancel(p.session_id, action_id)
        return {"outcome": str(result.outcome), "message": result.message}

    @app.get("/healthz")
    async def health():
        return {"ok": True, "model": rt.model_mode, "active_sessions": len(rt.active)}

    # ------------------------------------------------------------------ read API

    @app.get("/api/config")
    async def config():
        return {
            "model": rt.model_mode,
            "needs_code": bool(rt.settings.demo_access_code),
            "session_limit_seconds": rt.settings.session_time_limit_seconds,
            "employees": [
                {k: e[k] for k in ("id", "name", "title", "role", "location")}
                for e in rt.directory.employees.values()
            ],
        }

    @app.get("/api/clauses/{clause_id}")
    async def clause(clause_id: str):
        c = clause_by_id().get(clause_id.upper())
        if not c:
            raise HTTPException(404, "no such clause")
        return c.to_dict()

    @app.get("/api/records")
    async def records(kind: str | None = None, code: str = ""):
        if not rt.check_code(code):
            raise HTTPException(403, "access code required")
        k = ActionKind(kind) if kind else None
        rows = sorted(rt.store.records(k), key=lambda r: r["committed_at"], reverse=True)
        return {"records": rows}

    @app.post("/api/approver/token")
    async def approver_token(body: ApproverSignIn):
        if not rt.check_code(body.code):
            raise HTTPException(403, "access code required")
        emp = rt.directory.employee(body.approver_id)
        if not emp or emp["role"] == "team_lead":
            raise HTTPException(404, "not an approver")
        return {"token": rt.approver_token(emp["id"]), "approver_id": emp["id"]}

    @app.get("/api/approvals")
    async def approvals(token: str = Query(...)):
        approver_id = rt.approver_from_token(token)
        if not approver_id:
            raise HTTPException(403, "approver sign-in required")
        rows = [
            r
            for r in rt.store.records(ActionKind.REQUEST_APPROVAL)
            if r["fields"]["approver_id"] == approver_id
            and r.get("employee_id") != approver_id  # never your own request (PRC-2.6)
        ]
        for r in rows:
            requester = rt.directory.employee(r["employee_id"]) or {}
            r["requester_name"] = requester.get("name", r["employee_id"])
        rows.sort(key=lambda r: (r["status"] != "awaiting_approver", -r["committed_at"]))
        return {"approvals": rows}

    @app.post("/api/approvals/{reference}/decide")
    async def decide(reference: str, body: Decision):
        approver_id = rt.approver_from_token(body.token)
        if not approver_id:
            raise HTTPException(403, "approver sign-in required")
        result = rt.gate.approver_decide(reference, approver_id, body.approve)
        status = 200 if result.outcome.value in ("approved", "rejected") else 409
        return JSONResponse({"outcome": str(result.outcome), "message": result.message}, status)

    @app.get("/api/audit")
    async def audit(code: str = "", limit: int = 200):
        if not rt.check_code(code):
            raise HTTPException(403, "access code required")
        return {"rows": rt.audit.rows()[-limit:]}

    @app.post("/api/reset")
    async def reset(body: CodeOnly):
        if not rt.check_code(body.code):
            raise HTTPException(403, "access code required")
        seeded = reset_and_seed(rt.store, rt.audit)
        return {"ok": True, "seeded": seeded}

    # ------------------------------------------------------------------ live session

    @app.websocket("/ws")
    async def ws(socket: WebSocket):
        await socket.accept()
        send_lock = asyncio.Lock()

        async def emit(event: dict[str, Any]) -> None:
            async with send_lock:
                await socket.send_text(json.dumps(event, default=str))

        async def emit_audio(data: bytes) -> None:
            async with send_lock:
                await socket.send_bytes(data)

        try:
            start = json.loads(await asyncio.wait_for(socket.receive_text(), timeout=30))
        except (TimeoutError, json.JSONDecodeError, WebSocketDisconnect):
            await socket.close(code=1008)
            return
        employee = rt.directory.employee(str(start.get("employee_id", "")))
        if start.get("type") != "start" or not employee:
            await emit({"type": "error", "message": "unknown employee", "fatal": True})
            await socket.close(code=1008)
            return
        if not rt.check_code(start.get("code")):
            await emit({"type": "error", "message": "wrong access code", "fatal": True})
            await socket.close(code=1008)
            return
        if not rt.allow_new_session(time.time()):
            await emit({"type": "error", "message": BUSY_MESSAGE, "fatal": True})
            await socket.close(code=1013)
            return

        session_id = f"S-{uuid.uuid4().hex[:8]}"
        session = LiveSession(
            session_id=session_id,
            employee_id=employee["id"],
            gate=rt.gate,
            directory=rt.directory,
            index=rt.index,
            link_factory=rt.link_factory,
            emit=emit,
            emit_audio=emit_audio,
            after_commit=rt.after_commit,
        )
        try:
            await session.start()
        except Exception:
            log.exception("could not start model session")
            await emit(
                {"type": "error", "message": "could not start the voice model", "fatal": True}
            )
            await socket.close(code=1011)
            return
        rt.active[session_id] = session
        await emit(
            {
                "type": "ready",
                "session_id": session_id,
                "model": rt.model_mode,
                "employee": rt.directory.employee_view(employee["id"]),
                "limit_seconds": rt.settings.session_time_limit_seconds,
            }
        )

        async def pump_client() -> None:
            while True:
                msg = await socket.receive()
                if msg["type"] == "websocket.disconnect":
                    return
                if msg.get("bytes"):
                    await session.client_audio(msg["bytes"])
                elif msg.get("text"):
                    data = json.loads(msg["text"])
                    if data.get("type") == "end":
                        return
                    await session.client_message(data)

        tasks = [asyncio.create_task(pump_client()), asyncio.create_task(session.run())]
        try:
            limit = rt.settings.session_time_limit_seconds
            done, _ = await asyncio.wait(tasks, timeout=limit, return_when=asyncio.FIRST_COMPLETED)
            if not done:
                # Never cut a turn: let a pending read-back, a reply or a commit finish first.
                grace_end = time.monotonic() + SESSION_GRACE_SECONDS
                while (
                    session.busy()
                    and time.monotonic() < grace_end
                    and not any(t.done() for t in tasks)
                ):
                    await asyncio.sleep(0.5)
                with contextlib.suppress(Exception):
                    await emit(
                        {
                            "type": "ended",
                            "reason": "time limit",
                            "message": f"Session ended after {round(limit / 60)} minutes. "
                            "Start a new one any time.",
                        }
                    )
        except WebSocketDisconnect:
            pass
        finally:
            for t in tasks:
                t.cancel()
            await session.close()
            rt.active.pop(session_id, None)
            with contextlib.suppress(Exception):
                await socket.close()

    app.mount("/static", StaticFiles(directory=WEB), name="static")
    return app


app = create_app() if os.environ.get("ASKFIRST_NO_APP") != "1" else None
