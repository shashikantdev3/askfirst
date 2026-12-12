"""Two access codes, daily caps that survive a restart, and no session when the count is unknown.
Fake model only: nothing here can cost anything."""

import dataclasses

import pytest
from fastapi.testclient import TestClient

from app.config import load_settings
from app.quota import COLLECTION, DailyUse, HourlyUse, QuotaUnavailable, tier_of
from app.server import build_runtime, create_app
from app.store.docstore import MemoryDB
from tests.test_server import recv_until

JUDGE, GUEST = "judge-made-up-1", "guest-made-up-1"
W = "c" * 32


def make(db=None, **changes):
    settings = dataclasses.replace(
        load_settings(), demo_access_code=JUDGE, guest_access_code=GUEST, **changes
    )
    rt = build_runtime(settings=settings, model_mode="fake", quota_db=db or MemoryDB())
    return TestClient(create_app(rt)), rt


def start(client, code):
    """The first event after asking for a session."""
    with client.websocket_connect("/ws") as ws:
        ws.send_json({"type": "start", "employee_id": "E101", "code": code, "workspace": W})
        return ws.receive_json()


def test_which_code_is_which():
    s = dataclasses.replace(load_settings(), demo_access_code=JUDGE, guest_access_code=GUEST)
    assert (tier_of(JUDGE, s), tier_of(GUEST, s)) == ("judge", "guest")
    assert tier_of("", s) is None and tier_of(None, s) is None and tier_of("nope", s) is None
    no_guest = dataclasses.replace(s, guest_access_code="")
    assert tier_of("", no_guest) is None  # an empty guest code lets nobody in
    assert tier_of(GUEST, no_guest) is None
    same = dataclasses.replace(s, guest_access_code=JUDGE)
    assert tier_of(JUDGE, same) == "judge"


def test_defaults():
    s = load_settings()
    assert (s.judge_sessions_per_day, s.session_time_limit_seconds) == (25, 600)
    assert (s.guest_sessions_per_day, s.guest_session_limit_seconds) == (8, 240)


def test_guests_have_a_shorter_session():
    client, _ = make()
    assert start(client, JUDGE)["limit_seconds"] == 600
    assert start(client, GUEST)["limit_seconds"] == 240


def test_guests_cannot_use_up_the_judges_share():
    client, _ = make(guest_sessions_per_day=2, judge_sessions_per_day=2)
    assert [start(client, GUEST)["type"] for _ in range(3)] == ["ready", "ready", "error"]
    assert [start(client, JUDGE)["type"] for _ in range(3)] == ["ready", "ready", "error"]


def test_guests_cannot_use_up_the_judges_hour():
    client, _ = make(guest_sessions_per_hour=1, max_sessions_per_hour=1)
    assert start(client, GUEST)["type"] == "ready"
    busy = start(client, GUEST)
    assert busy["type"] == "error" and "busy" in busy["message"]
    assert start(client, JUDGE)["type"] == "ready"


def test_the_refusal_is_plain_and_offers_the_video():
    client, rt = make(guest_sessions_per_day=0, judge_sessions_per_day=0)
    for code, who in ((GUEST, "guest"), (JUDGE, "judges'")):
        ev = start(client, code)
        assert f"Today's {who} sessions are all used" in ev["message"]
        assert "midnight, India time" in ev["message"]
        assert ev["fatal"] and ev["video_url"] == rt.settings.video_url
    assert client.get("/api/config").json()["video_url"].startswith("https://")


def test_the_count_survives_a_restart_and_covers_every_instance():
    db = MemoryDB()  # stands for Firestore: the one thing the instances share
    first, _ = make(db, guest_sessions_per_day=2)
    second, _ = make(db, guest_sessions_per_day=2)
    assert start(first, GUEST)["type"] == "ready"
    assert start(second, GUEST)["type"] == "ready"
    restarted, _ = make(db, guest_sessions_per_day=2)
    assert [start(c, GUEST)["type"] for c in (first, second, restarted)] == ["error"] * 3


def test_a_new_day_starts_at_midnight_in_india():
    now = [1_765_564_100.0]  # 2025-12-12 23:58:20 in India
    use = DailyUse(MemoryDB(), clock=lambda: now[0])
    assert use.day() == "2025-12-12"
    assert use.take("sessions_guest", 1) and not use.take("sessions_guest", 1)
    now[0] += 120
    assert use.day() == "2025-12-13" and use.take("sessions_guest", 1)


class BrokenDB(MemoryDB):
    def transaction(self, fn):
        raise ConnectionError("Firestore is not reachable")


def test_no_session_when_the_count_cannot_be_read():
    client, rt = make(BrokenDB())
    for code in (JUDGE, GUEST):
        ev = start(client, code)
        assert ev["type"] == "error" and "cannot check today's limit" in ev["message"]
    assert rt.active == {}
    with pytest.raises(QuotaUnavailable):
        DailyUse(BrokenDB()).take("x", 5)


def test_a_wrong_or_refused_start_uses_nothing():
    db = MemoryDB()
    client, _ = make(db, max_sessions_per_hour=1)
    start(client, "wrong")
    assert db.all(COLLECTION) == []
    start(client, JUDGE)
    start(client, JUDGE)  # refused by the hour
    assert [d["used"] for d in db.all(COLLECTION)] == [1]


def test_hourly_brake_lets_go():
    now = [0.0]
    use = HourlyUse(clock=lambda: now[0])
    assert use.take("guest", 1) and not use.take("guest", 1)
    now[0] = 3700
    assert use.take("guest", 1)


# ------------------------------------------------------------------ the summariser is a model too


class CountingSummariser:
    name = "case-summariser agent"

    def __init__(self):
        self.calls = 0

    async def summarise(self, case):
        self.calls += 1
        return "Shashikant Dev asks for tooling from Brightline Tools."


def send_request(client, code):
    text = "/say Raise an approval request for the 4.2 lakh Brightline Tools invoice."
    with client.websocket_connect("/ws") as ws:
        ws.send_json({"type": "start", "employee_id": "E101", "code": code, "workspace": W})
        recv_until(ws, lambda e: e["type"] == "ready")
        ws.send_json({"type": "text", "text": text})
        recv_until(ws, lambda e: e.get("pending", {}).get("voice_ready"))
        ws.send_json({"type": "text", "text": "/say confirm"})
        recv_until(ws, lambda e: e.get("outcome") == "submitted_for_approval")


def test_summaries_by_the_model_are_capped_and_the_template_takes_over():
    client, rt = make(guest_sessions_per_day=2, guest_sessions_per_hour=9)
    rt.summariser = CountingSummariser()
    rt.daily.take("summaries_guest", 2)  # one of today's two is gone
    for _ in range(2):
        send_request(client, GUEST)
    assert rt.summariser.calls == 1
    rows = client.get("/api/records", headers={"X-Demo-Code": GUEST, "X-Workspace": W}).json()
    assert all(r["summary"] for r in rows["records"] if r["reference"] in ("AR-0021", "AR-0022"))


def test_no_model_summary_when_the_count_cannot_be_read():
    client, rt = make()
    rt.summariser = CountingSummariser()
    with client.websocket_connect("/ws") as ws:
        ws.send_json({"type": "start", "employee_id": "E101", "code": JUDGE, "workspace": W})
        recv_until(ws, lambda e: e["type"] == "ready")
        rt.daily.db = BrokenDB()
        text = "/say Raise an approval request for the 4.2 lakh Brightline Tools invoice."
        ws.send_json({"type": "text", "text": text})
        recv_until(ws, lambda e: e.get("pending", {}).get("voice_ready"))
        ws.send_json({"type": "text", "text": "/say confirm"})
        recv_until(ws, lambda e: e.get("outcome") == "submitted_for_approval")
    assert rt.summariser.calls == 0


# ------------------------------------------------------------------ the Gemini Enterprise register


def test_guests_cannot_touch_the_gemini_enterprise_register():
    client, rt = make()
    r = rt.gate.propose(
        "GE", "E101", "file_compliance_ticket",
        {"category": "data_sharing", "summary": "x", "severity": "low", "clause_id": "DSH-3.1"},
    )  # fmt: skip
    guest, judge = {"X-Demo-Code": GUEST}, {"X-Demo-Code": JUDGE}
    for path in ("/api/records", "/api/audit"):
        assert client.get(path, headers=guest | {"X-Workspace": "enterprise"}).status_code == 403
        assert client.get(path, headers=judge | {"X-Workspace": "enterprise"}).status_code == 200
    assert client.post("/api/reset", headers=guest).status_code == 403
    url = f"/api/pending/{r.action_id}"
    assert client.get(url, headers=guest | {"X-Workspace": W}).status_code == 404
    assert client.get(url, headers=judge | {"X-Workspace": W}).status_code == 200
    with client.websocket_connect("/ws") as ws:
        ws.send_json({"type": "start", "employee_id": "E101", "code": GUEST})
        assert ws.receive_json()["type"] == "error"
