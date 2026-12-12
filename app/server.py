"""FastAPI app: the voice page, the WebSocket session, the approver page and a small read API.

    uv run uvicorn app.server:app --reload            # offline, fake model (default)
    ASKFIRST_MODEL=live uv run uvicorn app.server:app  # Gemini Live on Vertex AI (paid)

Demo guards: one access code for judges and one for guests, a session time limit, and hourly and
daily session caps for each group (app/quota.py), so a public link cannot burn the cloud credit or
lock the judges out. Each browser has its own workspace
(app/workspace.py). The code, the workspace id and the approver token travel in headers, never in
a URL; headers, Origin check, size caps and rate limits are in app/security.py.
"""

import asyncio
import contextlib
import functools
import json
import logging
import os
import time
import uuid
from dataclasses import dataclass, field
from typing import Annotated, Any

from fastapi import Depends, FastAPI, Header, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from app.agents.summariser import TemplateSummariser, about_the_rule, build_case
from app.config import ROOT, Settings, load_settings
from app.gate import ConfirmationGate, MemoryAudit, MemoryStore
from app.gate.actions import ActionKind
from app.live.link import LinkFactory
from app.live.session import LiveSession
from app.policy.agent_search import make_index
from app.policy.corpus import clause_by_id
from app.policy.directory import Directory, load_directory
from app.policy.search import ClauseIndex
from app.quota import DailyUse, HourlyUse, QuotaUnavailable, Tier, plans, refusal, tier_of
from app.security import (
    MAX_AUDIO_BYTES,
    MAX_START_BYTES,
    MAX_TEXT_BYTES,
    SECURITY_HEADERS,
    ApproverTokens,
    WrongCodeLimit,
    client_address,
    same_origin,
)
from app.store.docstore import DocStore, MemoryDB
from app.workspace import SHARED, Workspace, Workspaces, workspace_id

log = logging.getLogger("askfirst")
WEB = ROOT / "web"
GUEST_SHARED = "this code opens your own demo register only"
SESSION_GRACE_SECONDS = 90  # at most this long past the limit, to finish a turn


@dataclass
class Runtime:
    settings: Settings
    directory: Directory  # employees and vendors, without any workspace's register
    workspaces: Workspaces
    audit: Any  # the shared sink: rows from every workspace
    index: ClauseIndex
    link_factory: LinkFactory
    model_mode: str
    summariser: Any = None
    daily: DailyUse = field(default_factory=lambda: DailyUse(MemoryDB()))
    hourly: HourlyUse = field(default_factory=HourlyUse)
    active: dict[str, LiveSession] = field(default_factory=dict)
    background: set = field(default_factory=set)
    tokens: ApproverTokens = field(default_factory=ApproverTokens)
    wrong_codes: WrongCodeLimit = field(default_factory=WrongCodeLimit)

    # The shared workspace (Gemini Enterprise, command line tools, tests).
    @property
    def store(self) -> Any:
        return self.workspaces.get(SHARED).store

    @property
    def gate(self) -> ConfirmationGate:
        return self.workspaces.get(SHARED).gate

    def case_for(self, ws: Workspace, record: dict[str, Any]) -> dict[str, Any]:
        text = json.dumps(record["fields"]).lower()
        names = [v for v in self.directory.vendors if v.lower() in text]
        vendor = self.directory.vendor_exact(names[0]) if names else None
        # The workspace's own directory: its exception count comes from this register.
        return build_case(record, ws.directory.employee(record["employee_id"]), vendor)

    async def may_summarise(self, tier: Tier) -> bool:
        """The summariser is a paid model call too: capped per group and day like the sessions."""
        cap = plans(self.settings)[tier].sessions_per_day
        try:
            return await asyncio.to_thread(self.daily.take, f"summaries_{tier}", cap)
        except QuotaUnavailable:
            return False

    async def after_commit(
        self, ws: Workspace, record: dict[str, Any], tier: Tier = "judge"
    ) -> None:
        """Approval requests get a summary: the template at once, then the summariser agent."""
        if record.get("kind") != "request_approval":
            return
        case = self.case_for(ws, record)
        quick = await TemplateSummariser().summarise(case)
        reason = ws.directory.reason_for(record["employee_id"], record["fields"])
        ws.store.update_record(
            record["reference"], reason=reason, summary=quick, summary_by="template"
        )
        if self.summariser is None or not await self.may_summarise(tier):
            return  # the template stays

        async def better() -> None:
            try:
                text = await self.summariser.summarise(case)
                if about_the_rule(text):
                    log.warning("summary explained the rule; template kept: %s", text)
                    return
                ws.store.update_record(
                    record["reference"], summary=text, summary_by=self.summariser.name
                )
            except Exception:
                log.exception("case summariser failed; template summary kept")

        task = asyncio.create_task(better())
        self.background.add(task)
        task.add_done_callback(self.background.discard)


def build_runtime(
    settings: Settings | None = None,
    link_factory: LinkFactory | None = None,
    model_mode: str | None = None,
    store: Any = None,
    audit: Any = None,
    quota_db: Any = None,
) -> Runtime:
    settings = settings or load_settings()
    seed = store is None and settings.store == "memory"
    db = make_db(settings)
    make_store = store_factory(db)
    directory = load_directory()
    audit = audit if audit is not None else make_audit(settings)
    workspaces = Workspaces(
        directory=directory,
        audit=audit,
        make_store=make_store,
        ttl_seconds=settings.pending_ttl_seconds,
    )
    workspaces.add_shared(store if store is not None else make_store(SHARED), seed=seed)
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
    return Runtime(
        settings,
        directory,
        workspaces,
        audit,
        make_index(settings),
        link_factory,
        mode,
        summariser,
        daily=DailyUse(quota_db or db or MemoryDB()),
    )


def make_db(settings: Settings):
    if settings.store != "firestore":
        return None
    from app.store.cloud import FirestoreDB

    return FirestoreDB(project=settings.project)


def store_factory(db):
    """Workspace id -> store. On Firestore the shared workspace keeps the collections the Agent
    Engine agent writes to; each browser's workspace is a document with its own subcollections."""
    if db is None:
        return lambda _ws_id: MemoryStore()
    return lambda ws_id: (
        DocStore(db) if ws_id == SHARED else DocStore(db, prefix=f"askfirst_workspaces/{ws_id}/")
    )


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
    approve: bool


class ApproverSignIn(BaseModel):
    approver_id: str


class ButtonConfirm(BaseModel):
    fields_hash: str = ""


def create_app(runtime: Runtime | None = None) -> FastAPI:
    rt = runtime or build_runtime()

    @contextlib.asynccontextmanager
    async def lifespan(_app: FastAPI):
        if rt.model_mode == "live":
            from app.live.adk_link import warm_up

            task = asyncio.create_task(warm_up(rt.settings))
            rt.background.add(task)
            task.add_done_callback(rt.background.discard)
        yield

    app = FastAPI(title="AskFirst", docs_url=None, redoc_url=None, lifespan=lifespan)
    app.state.rt = rt

    @app.middleware("http")
    async def security_headers(request, call_next):
        response = await call_next(request)
        response.headers.update(SECURITY_HEADERS)
        return response

    def check_caller(client: str, code: str | None) -> tuple[Tier | None, int]:
        """The caller's group, or None with the HTTP status to answer with."""
        if rt.wrong_codes.blocked(client):
            return None, 429
        tier = tier_of(code, rt.settings)
        if tier is None and code:  # an empty code is a page that has not asked yet, not a guess
            rt.wrong_codes.miss(client)
        return tier, 200 if tier else 403

    def caller_workspace(
        request: Request,
        x_demo_code: Annotated[str | None, Header()] = None,
        x_workspace: Annotated[str | None, Header()] = None,
    ) -> Workspace:
        """Every data endpoint: the demo code and the browser's workspace, both in headers."""
        client = client_address(request.headers, request.client.host if request.client else None)
        tier, status = check_caller(client, x_demo_code)
        if status == 429:
            raise HTTPException(429, "too many wrong codes; wait a few minutes")
        if not tier:
            raise HTTPException(403, "access code required")
        request.state.tier = tier
        try:
            if tier == "guest" and workspace_id(x_workspace) == SHARED:
                raise HTTPException(403, GUEST_SHARED)
            return rt.workspaces.get(x_workspace)
        except ValueError:
            raise HTTPException(400, "bad workspace id") from None

    Caller = Annotated[Workspace, Depends(caller_workspace)]

    def signed_in_approver(
        ws: Caller, authorization: Annotated[str | None, Header()] = None
    ) -> tuple[Workspace, str]:
        token = (authorization or "").removeprefix("Bearer ").strip()
        approver_id = rt.tokens.approver(token, ws.id)
        if not approver_id:
            raise HTTPException(403, "approver sign-in required")
        return ws, approver_id

    Approver = Annotated[tuple[Workspace, str], Depends(signed_in_approver)]

    def find_action(action_id: str, ws: Workspace, tier: Tier):
        found = rt.workspaces.find_pending(action_id, ws.id)
        if not found or (found[0].shared and tier == "guest"):
            raise HTTPException(404, "no such action")
        return found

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
    async def pending_card(action_id: str, caller: Caller, request: Request):
        ws, p = find_action(action_id, caller, request.state.tier)
        card = p.public_dict()  # never the number on the voice user's screen
        card["seconds_left"] = max(0, round(p.expires_at - ws.gate.clock()))
        card["shared"] = ws.shared
        if p.reference:
            card["record"] = ws.store.get_record(p.reference)
        return card

    @app.post("/api/pending/{action_id}/confirm")
    async def pending_confirm(
        action_id: str, body: ButtonConfirm, caller: Caller, request: Request
    ):
        ws, p = find_action(action_id, caller, request.state.tier)
        result = ws.gate.on_button_confirm(p.session_id, action_id, body.fields_hash)
        if result.committed:
            record = ws.store.get_record(result.reference)
            await rt.after_commit(ws, record, request.state.tier)
        return {
            "outcome": str(result.outcome),
            "message": result.user_text,
            "reference": result.reference,
            "shared": ws.shared,
        }

    @app.post("/api/pending/{action_id}/cancel")
    async def pending_cancel(action_id: str, caller: Caller, request: Request):
        ws, p = find_action(action_id, caller, request.state.tier)
        result = ws.gate.on_button_cancel(p.session_id, action_id)
        return {"outcome": str(result.outcome), "message": result.user_text}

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
            "voice_number": rt.settings.voice_number,
            "video_url": rt.settings.video_url,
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
    async def records(ws: Caller, kind: ActionKind | None = None):
        rows = sorted(ws.store.records(kind), key=lambda r: r["committed_at"], reverse=True)
        return {"records": rows}

    @app.post("/api/approver/token")
    async def approver_token(body: ApproverSignIn, ws: Caller):
        """Demo sign-in: a short-lived token bound to one approver in this workspace. In a real
        deployment the approver is the person signed in with the company's identity provider."""
        emp = rt.directory.employee(body.approver_id)
        if not emp or emp["role"] == "team_lead":
            raise HTTPException(404, "not an approver")
        return {"token": rt.tokens.issue(emp["id"], ws.id), "approver_id": emp["id"]}

    @app.get("/api/approvals")
    async def approvals(signed_in: Approver):
        ws, approver_id = signed_in
        rows = [
            r
            for r in ws.store.records(ActionKind.REQUEST_APPROVAL)
            if r["fields"]["approver_id"] == approver_id
            and r.get("employee_id") != approver_id  # never your own request (PRC-2.6)
        ]
        for r in rows:
            requester = rt.directory.employee(r["employee_id"]) or {}
            r["requester_name"] = requester.get("name", r["employee_id"])
            # The voice model wrote this text. If it argues the rule, leave it out: the reason on
            # this page comes from the server (after_commit).
            summary = str(r["fields"].get("summary", ""))
            r["details"] = "" if about_the_rule(summary) else summary
        rows.sort(key=lambda r: (r["status"] != "awaiting_approver", -r["committed_at"]))
        return {"approvals": rows}

    @app.post("/api/approvals/{reference}/decide")
    async def decide(reference: str, body: Decision, signed_in: Approver):
        ws, approver_id = signed_in
        result = ws.gate.approver_decide(reference, approver_id, body.approve)
        status = 200 if result.outcome.value in ("approved", "rejected") else 409
        return JSONResponse({"outcome": str(result.outcome), "message": result.user_text}, status)

    @app.get("/api/audit")
    async def audit(ws: Caller, limit: int = 200):
        return {"rows": ws.audit.rows()[-max(1, min(limit, 500)) :]}

    @app.post("/api/reset")
    async def reset(ws: Caller):
        """Back to the seed data, for the caller's workspace only."""
        return {"ok": True, "seeded": ws.reset(), "shared": ws.shared}

    # ------------------------------------------------------------------ live session

    @app.websocket("/ws")
    async def live(socket: WebSocket):
        if not same_origin(socket.headers):
            await socket.close(code=1008)  # before accept: the browser sees a refused connection
            return
        await socket.accept()
        send_lock = asyncio.Lock()

        async def emit(event: dict[str, Any]) -> None:
            async with send_lock:
                await socket.send_text(json.dumps(event, default=str))

        async def emit_audio(data: bytes) -> None:
            async with send_lock:
                await socket.send_bytes(data)

        try:
            first = await asyncio.wait_for(socket.receive_text(), timeout=30)
            start = json.loads(first) if len(first) <= MAX_START_BYTES else None
        except (TimeoutError, json.JSONDecodeError, WebSocketDisconnect, KeyError):
            start = None
        if not isinstance(start, dict):
            with contextlib.suppress(Exception):
                await socket.close(code=1008)
            return
        employee = rt.directory.employee(str(start.get("employee_id", "")))
        if start.get("type") != "start" or not employee:
            await emit({"type": "error", "message": "unknown employee", "fatal": True})
            await socket.close(code=1008)
            return
        client = client_address(socket.headers, socket.client.host if socket.client else None)
        tier, status = check_caller(client, str(start.get("code") or ""))
        if not tier:
            message = "wrong access code" if status == 403 else "too many wrong codes; wait a bit"
            await emit({"type": "error", "message": message, "fatal": True})
            await socket.close(code=1008)
            return
        try:
            wanted = str(start.get("workspace") or "")
            if tier == "guest" and workspace_id(wanted) == SHARED:
                raise ValueError("guests have their own register")
            # In a thread: a first visit seeds the workspace, which must not stall other sessions.
            ws = await asyncio.to_thread(rt.workspaces.get, wanted)
        except ValueError:
            await emit({"type": "error", "message": "bad workspace id", "fatal": True})
            await socket.close(code=1008)
            return
        # The hour first: a refusal there must not use up one of today's sessions.
        plan, reason = plans(rt.settings)[tier], None
        if not rt.hourly.take(tier, plan.sessions_per_hour):
            reason = "hour"
        else:
            try:
                left = await asyncio.to_thread(
                    rt.daily.take, f"sessions_{tier}", plan.sessions_per_day
                )
                reason = None if left else "day"
            except QuotaUnavailable:
                reason = "unknown"  # fail closed
        if reason:
            await emit(
                {
                    "type": "error",
                    "message": refusal(reason, plan),
                    "video_url": rt.settings.video_url,
                    "fatal": True,
                }
            )
            await socket.close(code=1013)
            return

        session_id = f"S-{uuid.uuid4().hex[:8]}"
        session = LiveSession(
            session_id=session_id,
            employee_id=employee["id"],
            gate=ws.gate,
            directory=ws.directory,
            index=rt.index,
            link_factory=rt.link_factory,
            emit=emit,
            emit_audio=emit_audio,
            after_commit=functools.partial(rt.after_commit, ws, tier=tier),
            voice_number=rt.settings.voice_number,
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
        ws.sessions += 1
        await emit(
            {
                "type": "ready",
                "session_id": session_id,
                "model": rt.model_mode,
                "employee": ws.directory.employee_view(employee["id"]),
                "limit_seconds": plan.session_seconds,
            }
        )

        async def pump_client() -> None:
            while True:
                msg = await socket.receive()
                if msg["type"] == "websocket.disconnect":
                    return
                if msg.get("bytes"):
                    if len(msg["bytes"]) > MAX_AUDIO_BYTES:
                        return  # the page never sends this; end the session
                    await session.client_audio(msg["bytes"])
                elif msg.get("text"):
                    if len(msg["text"]) > MAX_TEXT_BYTES:
                        return
                    try:
                        data = json.loads(msg["text"])
                    except json.JSONDecodeError:
                        continue
                    if not isinstance(data, dict):
                        continue
                    if data.get("type") == "end":
                        return
                    await session.client_message(data)

        tasks = [asyncio.create_task(pump_client()), asyncio.create_task(session.run())]
        try:
            limit = plan.session_seconds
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
            ws.sessions -= 1
            with contextlib.suppress(Exception):
                await socket.close()

    app.mount("/static", StaticFiles(directory=WEB), name="static")
    return app


app = create_app() if os.environ.get("ASKFIRST_NO_APP") != "1" else None
