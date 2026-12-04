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

from app.config import ROOT, Settings, load_settings
from app.gate import ConfirmationGate, MemoryAudit, MemoryStore
from app.gate.actions import ActionKind
from app.live.link import LinkFactory
from app.live.session import LiveSession
from app.policy.corpus import clause_by_id
from app.policy.directory import Directory, load_directory
from app.policy.search import ClauseIndex, LexicalIndex

log = logging.getLogger("askfirst")
WEB = ROOT / "web"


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
    session_starts: deque = field(default_factory=deque)
    active: dict[str, LiveSession] = field(default_factory=dict)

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
) -> Runtime:
    settings = settings or load_settings()
    directory = load_directory()
    store, audit = MemoryStore(), MemoryAudit()
    gate = ConfirmationGate(
        store,
        audit,
        get_employee=directory.employee,
        tier_rule=directory.tier_rule,
        known_names=directory.is_known_vendor,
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
    return Runtime(settings, directory, store, audit, gate, LexicalIndex(), link_factory, mode)


class Decision(BaseModel):
    approver_id: str
    approve: bool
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

    @app.get("/api/approvals")
    async def approvals(approver_id: str = Query(...), code: str = ""):
        if not rt.check_code(code):
            raise HTTPException(403, "access code required")
        rows = [
            r
            for r in rt.store.records(ActionKind.REQUEST_APPROVAL)
            if r["fields"]["approver_id"] == approver_id
        ]
        for r in rows:
            requester = rt.directory.employee(r["employee_id"]) or {}
            r["requester_name"] = requester.get("name", r["employee_id"])
        rows.sort(key=lambda r: (r["status"] != "awaiting_approver", -r["committed_at"]))
        return {"approvals": rows}

    @app.post("/api/approvals/{reference}/decide")
    async def decide(reference: str, body: Decision):
        if not rt.check_code(body.code):
            raise HTTPException(403, "access code required")
        result = rt.gate.approver_decide(reference, body.approver_id, body.approve)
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
        rt.store.reset()
        rt.audit.reset()
        return {"ok": True}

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
            await emit({"type": "error", "message": "demo is busy, try later", "fatal": True})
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
            done, _ = await asyncio.wait(
                tasks,
                timeout=rt.settings.session_time_limit_seconds,
                return_when=asyncio.FIRST_COMPLETED,
            )
            if not done:
                with contextlib.suppress(Exception):
                    await emit({"type": "ended", "reason": "time limit"})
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
