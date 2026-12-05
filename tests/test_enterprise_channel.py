"""The Gemini Enterprise (text) channel: typed text never commits; confirmation is handed off to
the AskFirst page, through the same gate, on a shared store. No model, no cloud."""

import pytest
from fastapi.testclient import TestClient

from app.agents.enterprise import TEXT_INSTRUCTION, EnterpriseTools
from app.gate import MemoryAudit
from app.server import build_runtime, create_app
from app.store.docstore import DocStore, MemoryDB


class Ctx:
    class session:  # noqa: N801 - mimics ADK's tool_context.session
        id = "chat-1"


@pytest.fixture
def shared():
    store = DocStore(MemoryDB())
    tools = EnterpriseTools(
        store=store, audit=MemoryAudit(), app_url="https://askfirst.example", employee_id="E101"
    )
    rt = build_runtime(model_mode="fake", store=store, audit=MemoryAudit())
    return tools, TestClient(create_app(rt)), store


SPEND = dict(
    action="log_spend_exception",
    clause_id="PRC-4.2",
    vendor="Deccan Hydraulics",
    amount_inr=230000,
    category="spares",
    justification="Press line 2 is down",
)


def test_text_channel_proposal_returns_confirm_link_and_commits_nothing(shared):
    tools, client, store = shared
    out = tools.propose_action(**SPEND, tool_context=Ctx())
    assert out["status"] == "proposed"
    assert out["confirm_url"].startswith("https://askfirst.example/confirm/PA-")
    assert "typed text cannot confirm" in out["instruction"]
    assert store.records() == []


def test_confirm_page_commits_through_the_gate(shared):
    tools, client, store = shared
    out = tools.propose_action(**SPEND, tool_context=Ctx())
    action_id = out["confirm_url"].rsplit("/", 1)[1]
    assert client.get(f"/confirm/{action_id}").status_code == 200
    card = client.get(f"/api/pending/{action_id}").json()
    assert card["fields"]["amount_inr"] == 230000
    bad = client.post(f"/api/pending/{action_id}/confirm", json={"fields_hash": "x" * 64})
    assert bad.json()["outcome"] == "stale_confirm"
    ok = client.post(f"/api/pending/{action_id}/confirm", json={"fields_hash": card["fields_hash"]})
    assert ok.json()["outcome"] == "committed"
    [record] = store.records()
    assert record["confirmed_by"] == "confirm_button"
    again = client.post(
        f"/api/pending/{action_id}/confirm", json={"fields_hash": card["fields_hash"]}
    )
    assert again.json()["outcome"] == "already_committed"


def test_text_channel_high_risk_needs_approver(shared):
    tools, _, store = shared
    out = tools.propose_action(**{**SPEND, "amount_inr": 420000}, tool_context=Ctx())
    assert out["status"] == "needs_approver"
    assert "confirm_url" not in out


def test_text_channel_search_returns_facts_needed(shared):
    tools, _, _ = shared
    out = tools.search_policy("Can I approve the Deccan Hydraulics invoice?")
    assert out["clauses"]
    assert "amount" in out["facts_needed"]


def test_cancel_from_confirm_page(shared):
    tools, client, store = shared
    action_id = tools.propose_action(**SPEND, tool_context=Ctx())["confirm_url"].rsplit("/", 1)[1]
    assert client.post(f"/api/pending/{action_id}/cancel", json={}).json()["outcome"] == "cancelled"
    assert store.get_pending(action_id).state == "cancelled"


def test_instruction_formats_without_template_braces():
    text = TEXT_INSTRUCTION.format(employee_id="E101")
    assert "{" not in text and "}" not in text


class SignedIn(Ctx):
    def __init__(self, user_id):
        self.user_id = user_id


def test_signed_in_user_acts_as_their_own_employee(shared, monkeypatch):
    tools, _client, store = shared
    assert tools.employee_for("Meera.Iyer@larkspur.example") == "E103"
    assert tools.employee_for("someone@else.example") == "E101"  # demo default
    assert (
        tools.get_employee(tool_context=SignedIn("meera.iyer@larkspur.example"))["employee"]["id"]
        == "E103"
    )
    small = {**SPEND, "amount_inr": 50000}  # within Vikram's ceiling of 62,500
    tools.propose_action(**small, tool_context=SignedIn("vikram.rao@larkspur.example"))
    [pending] = [p for p in store.db.all(store.c_pending)]
    assert pending["employee_id"] == "E102"


def test_real_accounts_come_from_the_environment(monkeypatch):
    from app.agents.enterprise import load_user_map

    monkeypatch.setenv("ASKFIRST_GE_USERS", '{"Owner@Example.com": "E201"}')
    assert load_user_map()["owner@example.com"] == "E201"


def test_typed_read_back_points_to_the_confirm_button(shared):
    tools, _client, _store = shared
    out = tools.propose_action(**SPEND, tool_context=Ctx())
    assert out["read_back"].endswith(
        "Press Confirm on the AskFirst page to go ahead, or tell me what to change."
    )
    assert "Say confirm" not in out["read_back"]
