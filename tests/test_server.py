"""HTTP and WebSocket API with the fake model. No network."""

import dataclasses

import pytest
from fastapi.testclient import TestClient

from app.config import load_settings
from app.server import build_runtime, create_app


def make_client(**settings_changes):
    settings = dataclasses.replace(load_settings(), **settings_changes)
    rt = build_runtime(settings=settings, model_mode="fake")
    return TestClient(create_app(rt)), rt


def recv_until(ws, predicate, limit=60):
    seen = []
    for _ in range(limit):
        event = ws.receive_json()
        seen.append(event)
        if predicate(event):
            return event, seen
    raise AssertionError(f"condition not met; saw {[e['type'] for e in seen]}")


def test_pages_and_config():
    client, _ = make_client()
    assert client.get("/").status_code == 200
    assert client.get("/approver").status_code == 200
    assert client.get("/static/app.js").status_code == 200
    cfg = client.get("/api/config").json()
    assert cfg["model"] == "fake"
    assert len(cfg["employees"]) == 8
    assert client.get("/api/clauses/PRC-4.2").json()["clause_id"] == "PRC-4.2"
    assert client.get("/api/clauses/XYZ-1").status_code == 404


def test_full_flow_over_websocket():
    client, rt = make_client()
    with client.websocket_connect("/ws") as ws:
        ws.send_json({"type": "start", "employee_id": "E101"})
        ready = ws.receive_json()
        assert ready["type"] == "ready" and ready["employee"]["id"] == "E101"
        ws.send_json(
            {
                "type": "text",
                "text": "/say Line 2 is down. Log a spend exception for "
                "2.3 lakh with Deccan Hydraulics.",
            }
        )
        pending, _ = recv_until(ws, lambda e: e.get("pending", {}).get("voice_ready"))
        assert pending["pending"]["fields"]["vendor"] == "Deccan Hydraulics"
        ws.send_json({"type": "text", "text": "confirm"})  # typed: must not commit
        ws.send_json({"type": "text", "text": "/say confirm"})  # simulated speech: commits
        done, seen = recv_until(ws, lambda e: e["type"] == "gate" and e["outcome"] == "committed")
        assert done["reference"] == "SE-0103"  # seeded history ends at SE-0102
        assert done["record"]["confirmed_by"] == "user_audio_transcription"
        ws.send_json({"type": "end"})
    records = client.get("/api/records").json()["records"]
    assert records[0]["reference"] == "SE-0103"
    assert {"SE-0100", "AR-0020"} <= {r["reference"] for r in records}
    audit = client.get("/api/audit").json()["rows"]
    assert any(r["event"] == "commit" for r in audit)


def test_approver_flow_over_http():
    client, rt = make_client()
    with client.websocket_connect("/ws") as ws:
        ws.send_json({"type": "start", "employee_id": "E101"})
        ws.receive_json()
        ws.send_json(
            {
                "type": "text",
                "text": "/say Raise an approval request for the 4.2 lakh Brightline Tools invoice.",
            }
        )
        recv_until(ws, lambda e: e.get("pending", {}).get("voice_ready"))
        ws.send_json({"type": "text", "text": "/say confirm"})
        done, _ = recv_until(
            ws, lambda e: e["type"] == "gate" and e["outcome"] == "submitted_for_approval"
        )
        ref = done["reference"]
    ravi, kavita = approver_token(client, "E201"), approver_token(client, "E202")
    rows = client.get("/api/approvals", headers=bearer(ravi)).json()["approvals"]
    assert rows[0]["reference"] == ref and rows[0]["status"] == "awaiting_approver"
    # an id in the URL is not enough: no token, or a forged one, is refused
    assert client.get("/api/approvals", params={"approver_id": "E201"}).status_code == 403
    assert client.get("/api/approvals", params={"token": ravi}).status_code == 403  # not in URLs
    assert client.get("/api/approvals", headers=bearer("E201.0000")).status_code == 403
    url = f"/api/approvals/{ref}/decide"
    wrong = client.post(url, json={"approve": True}, headers=bearer(kavita))
    assert wrong.status_code == 409  # signed in, but not the named approver
    ok = client.post(url, json={"approve": True}, headers=bearer(ravi))
    assert ok.json()["outcome"] == "approved"


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def approver_token(client, approver_id: str) -> str:
    r = client.post("/api/approver/token", json={"approver_id": approver_id})
    assert r.status_code == 200
    return r.json()["token"]


CODE = {"X-Demo-Code": "larkspur-demo"}


def test_access_code_is_enforced():
    client, _ = make_client(demo_access_code="larkspur-demo")
    assert client.get("/api/records").status_code == 403
    assert client.get("/api/records", params={"code": "larkspur-demo"}).status_code == 403
    assert client.get("/api/records", headers=CODE).status_code == 200
    assert client.post("/api/reset", headers={"X-Demo-Code": "nope"}).status_code == 403
    with client.websocket_connect("/ws") as ws:
        ws.send_json({"type": "start", "employee_id": "E101", "code": "wrong"})
        assert ws.receive_json()["message"] == "wrong access code"
    with client.websocket_connect("/ws") as ws:
        ws.send_json({"type": "start", "employee_id": "E101", "code": "larkspur-demo"})
        assert ws.receive_json()["type"] == "ready"


def test_sessions_per_hour_limit():
    client, _ = make_client(max_sessions_per_hour=2)
    for _ in range(2):
        with client.websocket_connect("/ws") as ws:
            ws.send_json({"type": "start", "employee_id": "E102"})
            assert ws.receive_json()["type"] == "ready"
    with client.websocket_connect("/ws") as ws:
        ws.send_json({"type": "start", "employee_id": "E102"})
        assert "busy right now" in ws.receive_json()["message"]


@pytest.mark.parametrize("employee", ["", "E999", "<script>"])
def test_unknown_employee_rejected(employee):
    client, _ = make_client()
    with client.websocket_connect("/ws") as ws:
        ws.send_json({"type": "start", "employee_id": employee})
        assert ws.receive_json()["message"] == "unknown employee"


def test_reset_clears_records():
    client, rt = make_client()
    rt.gate.propose(
        "S",
        "E101",
        "file_compliance_ticket",
        {"category": "data_sharing", "summary": "x", "severity": "low", "clause_id": "DSH-3.1"},
    )
    assert client.post("/api/reset").json() == {"ok": True, "seeded": 5, "shared": True}
    assert rt.store.open_pending("S") is None


def test_reset_restores_seed_and_counters():
    client, rt = make_client()
    rt.store.put_record({**rt.store.get_record("SE-0100"), "reference": "SE-0500"})
    client.post("/api/reset")
    refs = {r["reference"] for r in client.get("/api/records").json()["records"]}
    assert "SE-0500" not in refs and "SE-0102" in refs


def test_approval_request_gets_a_summary():
    client, rt = make_client()
    with client.websocket_connect("/ws") as ws:
        ws.send_json({"type": "start", "employee_id": "E101"})
        ws.receive_json()
        ws.send_json(
            {
                "type": "text",
                "text": "/say Raise an approval request for the 4.2 lakh Brightline Tools invoice.",
            }
        )
        recv_until(ws, lambda e: e.get("pending", {}).get("voice_ready"))
        ws.send_json({"type": "text", "text": "/say confirm"})
        done, _ = recv_until(
            ws, lambda e: e["type"] == "gate" and e["outcome"] == "submitted_for_approval"
        )
    token = approver_token(client, "E201")
    rows = client.get("/api/approvals", headers=bearer(token)).json()["approvals"]
    row = next(r for r in rows if r["reference"] == done["reference"])
    assert "Shashikant Dev" in row["summary"]
    assert "2,50,000" in row["reason"]  # the exception ceiling
    assert row["summary_by"] == "template"


def test_approver_cannot_see_or_decide_their_own_request():
    client, rt = make_client()
    rt.store.put_record(
        {
            "reference": "AR-0090", "kind": "request_approval", "employee_id": "E201",
            "status": "awaiting_approver", "tier": "high", "confirmed_by": "confirm_button",
            "session_id": "t", "action_id": "t-1", "fields_hash": "t", "committed_at": 1.0,
            "fields": {"approver_id": "E201", "subject": "Own request", "summary": "x",
                       "amount_inr": 500000, "clause_id": "PRC-5.1"},
        }
    )  # fmt: skip
    ravi = approver_token(client, "E201")
    listed = client.get("/api/approvals", headers=bearer(ravi)).json()["approvals"]
    assert "AR-0090" not in [r["reference"] for r in listed]
    r = client.post("/api/approvals/AR-0090/decide", json={"approve": True}, headers=bearer(ravi))
    assert r.status_code == 409 and "own request" in r.json()["message"]
    assert rt.store.get_record("AR-0090")["status"] == "awaiting_approver"
