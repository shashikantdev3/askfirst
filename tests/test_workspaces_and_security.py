"""Each browser has its own register, and the public demo's HTTP and WebSocket hardening."""

import re

import pytest
from starlette.websockets import WebSocketDisconnect

from app.config import ROOT
from app.security import ApproverTokens, WrongCodeLimit, client_address
from app.store.docstore import DocStore, MemoryDB
from app.workspace import SHARED, Workspaces, workspace_id
from tests.test_server import approver_token, bearer, make_client, recv_until

A, B = "a" * 32, "b" * 32
EXCEPTION = "/say Line 2 is down. Log a spend exception for {} lakh with {}."


def log_one(client, workspace, amount="2.4", vendor="Deccan Hydraulics"):
    """The README script's first action, by simulated voice, in one browser's workspace."""
    with client.websocket_connect("/ws") as ws:
        ws.send_json({"type": "start", "employee_id": "E101", "workspace": workspace})
        recv_until(ws, lambda e: e["type"] == "ready")
        ws.send_json({"type": "text", "text": EXCEPTION.format(amount, vendor)})
        ev, _ = recv_until(
            ws,
            lambda e: (
                e.get("pending", {}).get("voice_ready") or e.get("outcome") == "needs_approver"
            ),
        )
        if ev.get("outcome") == "needs_approver":
            return "needs_approver"
        ws.send_json({"type": "text", "text": "/say confirm"})
        done, _ = recv_until(ws, lambda e: e["type"] == "gate" and e.get("reference"))
        return done["reference"]


# ------------------------------------------------------------------ workspaces


def test_two_visitors_each_get_the_readme_result():
    client, _ = make_client()
    assert log_one(client, A) == "SE-0103"
    assert log_one(client, B) == "SE-0103"  # not refused, not SE-0104
    # and the second step of the script: the third exception in the quarter is refused (PRC-4.4)
    assert log_one(client, A, "2.2", "Kaveri Castings") == "needs_approver"
    assert log_one(client, B, "2.2", "Kaveri Castings") == "needs_approver"


def test_two_visitors_at_the_same_time():
    client, _ = make_client()
    with client.websocket_connect("/ws") as a, client.websocket_connect("/ws") as b:
        for ws, wid in ((a, A), (b, B)):
            ws.send_json({"type": "start", "employee_id": "E101", "workspace": wid})
            recv_until(ws, lambda e: e["type"] == "ready")
            ws.send_json({"type": "text", "text": EXCEPTION.format("2.4", "Deccan Hydraulics")})
        for ws in (a, b):
            recv_until(ws, lambda e: e.get("pending", {}).get("voice_ready"))
        for ws in (b, a):
            ws.send_json({"type": "text", "text": "/say confirm"})
        refs = [
            recv_until(ws, lambda e: e["type"] == "gate" and e.get("reference"))[0]["reference"]
            for ws in (a, b)
        ]
    assert refs == ["SE-0103", "SE-0103"]


def test_reset_touches_only_the_callers_workspace():
    client, _ = make_client()
    log_one(client, A)
    log_one(client, B)

    def refs(wid):
        rows = client.get("/api/records", headers={"X-Workspace": wid}).json()["records"]
        return {r["reference"] for r in rows}

    assert client.post("/api/reset", headers={"X-Workspace": A}).json()["seeded"] == 5
    assert "SE-0103" not in refs(A)
    assert "SE-0103" in refs(B)
    assert "SE-0103" not in refs(SHARED)


def test_gate_log_and_approvals_stay_in_the_workspace():
    client, _ = make_client()
    log_one(client, A)
    ha, hb = {"X-Workspace": A}, {"X-Workspace": B}
    rows = client.get("/api/audit", headers=ha).json()["rows"]
    assert any(r["event"] == "commit" for r in rows)
    assert client.get("/api/audit", headers=hb).json()["rows"] == []
    token = client.post("/api/approver/token", json={"approver_id": "E201"}, headers=ha).json()[
        "token"
    ]
    assert client.get("/api/approvals", headers=ha | bearer(token)).status_code == 200
    assert client.get("/api/approvals", headers=hb | bearer(token)).status_code == 403


def test_enterprise_actions_open_in_any_browser_and_stay_shared():
    client, rt = make_client()
    r = rt.gate.propose(
        "GE", "E101", "log_spend_exception",
        {"vendor": "Deccan Hydraulics", "amount_inr": 240000, "category": "spares",
         "justification": "Line down", "clause_id": "PRC-4.2"},
    )  # fmt: skip
    card = client.get(f"/api/pending/{r.action_id}", headers={"X-Workspace": A}).json()
    assert card["shared"] and "screen_number" not in card
    done = client.post(
        f"/api/pending/{r.action_id}/confirm",
        json={"fields_hash": card["fields_hash"]},
        headers={"X-Workspace": A},
    ).json()
    assert done["reference"] == "SE-0103" and done["shared"]
    assert log_one(client, A) == "SE-0103"  # the visitor's own register is untouched


def test_one_browser_cannot_open_anothers_action():
    client, rt = make_client()
    ws = rt.workspaces.get(A)
    r = ws.gate.propose(
        "S", "E101", "file_compliance_ticket",
        {"category": "data_sharing", "summary": "x", "severity": "low", "clause_id": "DSH-3.1"},
    )  # fmt: skip
    assert client.get(f"/api/pending/{r.action_id}", headers={"X-Workspace": A}).status_code == 200
    assert client.get(f"/api/pending/{r.action_id}", headers={"X-Workspace": B}).status_code == 404


def test_workspaces_on_the_document_store_do_not_mix():
    """The Firestore layout: one database, a path prefix per workspace."""
    from app.gate import MemoryAudit
    from app.policy.directory import load_directory

    db = MemoryDB()
    spaces = Workspaces(
        directory=load_directory(),
        audit=MemoryAudit(),
        make_store=lambda i: DocStore(db, prefix=f"askfirst_workspaces/{i}/"),
        ttl_seconds=60,
    )
    a, b = spaces.get(A), spaces.get(B)
    a.store.put_record({**a.store.get_record("SE-0102"), "reference": "SE-0103"})
    assert a.directory.employee("E101")["exceptions_used_this_quarter"] >= 1
    assert b.store.get_record("SE-0103") is None
    a.reset()
    assert a.store.get_record("SE-0103") is None and b.store.get_record("SE-0102")


@pytest.mark.parametrize("bad", ["../x", "A" * 31, "g" * 32, "a/b", "a" * 33])
def test_bad_workspace_ids_are_refused(bad):
    with pytest.raises(ValueError):
        workspace_id(bad)
    client, _ = make_client()
    assert client.get("/api/records", headers={"X-Workspace": bad}).status_code == 400


def test_idle_workspaces_are_evicted_but_never_one_in_use(monkeypatch):
    import app.workspace as w

    monkeypatch.setattr(w, "MAX_WORKSPACES", 3)
    _, rt = make_client()
    rt.workspaces.get("0" * 32).sessions = 1
    for i in range(1, 8):
        rt.workspaces.get(f"{i}" * 32)
    assert {SHARED, "0" * 32, "7" * 32} == set(rt.workspaces._open)


# ------------------------------------------------------------------ headers and pages


@pytest.mark.parametrize(
    "path", ["/", "/approver", "/confirm/PA-1", "/static/app.js", "/api/config"]
)
def test_security_headers(path):
    client, _ = make_client()
    h = client.get(path).headers
    assert "frame-ancestors 'none'" in h["content-security-policy"]
    assert "unsafe" not in h["content-security-policy"]
    assert h["x-frame-options"] == "DENY"
    assert h["referrer-policy"] == "no-referrer"
    assert "microphone=(self)" in h["permissions-policy"]


def test_pages_have_no_inline_script_or_style():
    """So the policy above needs no exceptions."""
    for page in (ROOT / "web").glob("*.html"):
        html = page.read_text(encoding="utf-8")
        assert not re.search(r"<script(?![^>]*\bsrc=)", html), page.name
        assert not re.search(r"<style|\sstyle=|\son[a-z]+=|javascript:", html), page.name


def test_no_code_or_token_in_any_url_the_pages_build():
    for js in (ROOT / "web").glob("*.js"):
        text = js.read_text(encoding="utf-8")
        assert not re.search(r"[?&](code|token)=[$`]", text), js.name
        assert "URLSearchParams({" not in text, js.name


# ------------------------------------------------------------------ approver tokens


def test_approver_token_cannot_be_forged_from_public_values(monkeypatch):
    import hmac

    monkeypatch.delenv("ASKFIRST_APPROVER_SECRET", raising=False)
    client, rt = make_client()
    real = approver_token(client, "E201")
    approver, expires, _ = real.split(".")
    public = "made-up-public-code"  # the old key was built from the code and the project id
    for key in ("", f"{public}::askfirst-approver", f"{public}:project:askfirst-approver"):
        sig = hmac.new(key.encode(), f"E201|{SHARED}|{expires}".encode(), "sha256").hexdigest()
        r = client.get("/api/approvals", headers=bearer(f"{approver}.{expires}.{sig}"))
        assert r.status_code == 403
    assert ApproverTokens().approver(real, SHARED) is None  # another process, another key


def test_approver_token_expires_and_is_bound():
    now = [1000.0]
    tokens = ApproverTokens(ttl_seconds=60, clock=lambda: now[0])
    t = tokens.issue("E201", A)
    assert tokens.approver(t, A) == "E201"
    assert tokens.approver(t, B) is None
    assert tokens.approver(t.replace("E201", "E301"), A) is None
    assert tokens.approver(t.replace(".1060.", ".9999."), A) is None
    now[0] += 61
    assert tokens.approver(t, A) is None


def test_shared_secret_lets_two_instances_agree(monkeypatch):
    monkeypatch.setenv("ASKFIRST_APPROVER_SECRET", "x" * 40)
    assert ApproverTokens().approver(ApproverTokens().issue("E201", A), A) == "E201"
    monkeypatch.setenv("ASKFIRST_APPROVER_SECRET", "short")  # too weak: ignored
    assert ApproverTokens().approver(ApproverTokens().issue("E201", A), A) is None


# ------------------------------------------------------------------ WebSocket and codes


def test_websocket_refuses_another_sites_page():
    client, _ = make_client()
    evil = {"origin": "https://evil.example"}
    with pytest.raises(WebSocketDisconnect), client.websocket_connect("/ws", headers=evil):
        pass
    with client.websocket_connect("/ws", headers={"origin": "http://testserver"}) as ws:
        ws.send_json({"type": "start", "employee_id": "E101"})
        assert ws.receive_json()["type"] == "ready"


@pytest.mark.parametrize("payload", ["x" * 5000, b"\0" * 40_000])
def test_websocket_ends_on_an_oversized_message(payload):
    client, rt = make_client()
    with client.websocket_connect("/ws") as ws:
        ws.send_json({"type": "start", "employee_id": "E101"})
        ws.receive_json()
        ws.send_text(payload) if isinstance(payload, str) else ws.send_bytes(payload)
        with pytest.raises(WebSocketDisconnect):
            ws.receive_json()
    assert rt.active == {}


def test_websocket_survives_malformed_json():
    client, _ = make_client()
    with client.websocket_connect("/ws") as ws:
        ws.send_json({"type": "start", "employee_id": "E101"})
        ws.receive_json()
        ws.send_text("{not json")
        ws.send_text("[1, 2]")
        ws.send_json({"type": "text", "text": "Can I approve a 4.2 lakh invoice?"})
        recv_until(ws, lambda e: e["type"] == "turn_complete")
    with client.websocket_connect("/ws") as ws:
        ws.send_text("[]")
        with pytest.raises(WebSocketDisconnect):
            ws.receive_json()


def test_wrong_codes_are_rate_limited():
    client, rt = make_client(demo_access_code="larkspur-demo")
    for _ in range(50):  # a page that has not asked for the code yet is not guessing
        assert client.get("/api/records").status_code == 403
    for i in range(30):
        assert client.get("/api/records", headers={"X-Demo-Code": f"g{i}"}).status_code == 403
    right = {"X-Demo-Code": "larkspur-demo"}
    assert client.get("/api/records", headers=right).status_code == 429
    with client.websocket_connect("/ws") as ws:
        ws.send_json({"type": "start", "employee_id": "E101", "code": "larkspur-demo"})
        assert "too many" in ws.receive_json()["message"]


def test_wrong_code_limit_passes_with_time():
    now = [0.0]
    limit = WrongCodeLimit(limit=2, window=10, clock=lambda: now[0])
    limit.miss("a")
    limit.miss("a")
    assert limit.blocked("a") and not limit.blocked("b")
    now[0] = 11
    assert not limit.blocked("a")


def test_client_address_is_not_spoofable_on_cloud_run(monkeypatch):
    headers = {"x-forwarded-for": "1.1.1.1, 203.0.113.9"}
    assert client_address(headers, "10.0.0.1") == "10.0.0.1"
    monkeypatch.setenv("K_SERVICE", "askfirst")
    assert client_address(headers, "10.0.0.1") == "203.0.113.9"


def test_the_reason_counts_this_workspaces_exceptions():
    client, rt = make_client()
    log_one(client, A)  # the second exception of the quarter, in A only
    ws = rt.workspaces.get(A)
    fields = {"amount_inr": 220_000, "clause_id": "PRC-5.1"}
    used = lambda w: w.directory.employee("E101")["exceptions_used_this_quarter"]  # noqa: E731
    assert used(ws) == 2 and used(rt.workspaces.get(B)) == 1
    assert "PRC-4.4" in ws.directory.reason_for("E101", fields)
    assert "PRC-4.4" not in rt.workspaces.get(B).directory.reason_for("E101", fields)
