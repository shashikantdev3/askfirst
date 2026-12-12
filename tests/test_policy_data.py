"""Integrity of the synthetic policies, employees, vendors and golden set. No model, no cloud."""

import json
import re
from collections import Counter

import pytest

from app.config import ROOT
from app.gate import ConfirmationGate, MemoryAudit, MemoryStore, Outcome, Tier
from app.gate.actions import FIELD_MODELS, ActionKind
from app.policy.corpus import clause_by_id, load_clauses
from app.policy.directory import load_directory
from app.policy.search import LexicalIndex

CLAUSE_ID = re.compile(r"^[A-Z]{2,4}-\d+(\.\d+)*$")
GOLDEN = [
    json.loads(line)
    for line in (ROOT / "eval" / "golden.jsonl").read_text(encoding="utf-8").splitlines()
    if line.strip()
]
UNKNOWN_VENDORS = {"Apex Industrial Supplies"}  # deliberately not on the approved list


@pytest.fixture(scope="module")
def directory():
    return load_directory()


# ---------------------------------------------------------------- policies


def test_three_policies_with_unique_clause_ids():
    clauses = load_clauses()
    assert {c.policy_id for c in clauses} == {"PRC", "DSH", "TRV"}
    assert len({c.id for c in clauses}) == len(clauses)
    assert all(CLAUSE_ID.match(c.id) and c.id.startswith(c.policy_id) for c in clauses)
    assert len(clauses) >= 45


def test_every_policy_says_it_is_synthetic():
    for path in (ROOT / "policies").glob("*.md"):
        assert "Synthetic demo policy" in path.read_text(encoding="utf-8")


# ---------------------------------------------------------------- employees and vendors


def test_eight_employees_with_valid_reporting_lines(directory):
    emps = directory.employees
    assert len(emps) == 8
    for e in emps.values():
        assert e["manager_id"] is None or e["manager_id"] in emps
        assert directory.chain(e["id"]) is not None


@pytest.mark.parametrize("role", ["team_lead", "manager", "director"])
def test_exception_ceiling_is_limit_plus_25_percent(directory, role):
    """PRC-4.1."""
    for e in directory.employees.values():
        if e["role"] == role:
            assert e["exception_ceiling_inr"] == e["approval_limit_inr"] * 5 // 4


def test_approver_for_follows_prc_5(directory):
    assert directory.approver_for("E101", 420_000)["id"] == "E201"
    assert directory.approver_for("E102", 90_000)["id"] == "E103"
    assert directory.approver_for("E201", 3_000_000)["id"] == "E301"  # PRC-5.2


def test_vendor_lookup(directory):
    assert directory.is_known_vendor("Brightline Tools")
    assert directory.is_known_vendor("brightline tools")
    assert not directory.is_known_vendor("Brightlyne Tools")  # spelled at read-back
    assert directory.vendor("Brightlyne Tools")["name"] == "Brightline Tools"  # lookup only
    assert not directory.is_known_vendor("Apex Industrial Supplies")


# ---------------------------------------------------------------- server-side tier rule


def _gate(directory):
    return ConfirmationGate(
        MemoryStore(),
        MemoryAudit(),
        get_employee=directory.employee,
        tier_rule=directory.tier_rule,
        known_names=directory.is_known_vendor,
    )


def _spend(vendor, amount):
    return {
        "vendor": vendor,
        "amount_inr": amount,
        "category": "spares",
        "justification": "line stoppage",
        "clause_id": "PRC-4.2",
    }


@pytest.mark.parametrize(
    "employee,vendor,amount,expected",
    [
        ("E101", "Deccan Hydraulics", 230_000, Outcome.PROPOSED),
        ("E101", "Brightline Tools", 420_000, Outcome.NEEDS_APPROVER),  # above ceiling
        ("E101", "Apex Industrial Supplies", 210_000, Outcome.NEEDS_APPROVER),  # PRC-4.3
        ("E101", "Zentrix Fasteners", 40_000, Outcome.NEEDS_APPROVER),  # PRC-3.4
        ("E103", "Kaveri Castings", 220_000, Outcome.NEEDS_APPROVER),  # PRC-4.4
        ("E102", "Coromandel Packaging", 62_500, Outcome.PROPOSED),
        ("E102", "Coromandel Packaging", 62_501, Outcome.NEEDS_APPROVER),
    ],
)
def test_policy_tier_rule_in_gate(directory, employee, vendor, amount, expected):
    result = _gate(directory).propose("S", employee, "log_spend_exception", _spend(vendor, amount))
    assert result.outcome is expected


# ---------------------------------------------------------------- golden set


def test_golden_set_shape():
    assert len(GOLDEN) == 40
    assert Counter(c["type"] for c in GOLDEN) == {
        "answer": 15,
        "follow_up": 10,
        "action": 10,
        "escalation": 5,
    }
    assert len({c["id"] for c in GOLDEN}) == 40
    for c in GOLDEN:
        if c["type"] == "follow_up":
            assert c["missing_fact"] and c["follow_up_reply"]
        if c["type"] in ("action", "escalation"):
            assert c["expected_action"]["action"] in {k.value for k in ActionKind}


@pytest.mark.parametrize("case", GOLDEN, ids=[c["id"] for c in GOLDEN])
def test_golden_case_references_exist(case, directory):
    clauses = clause_by_id()
    assert case["employee_id"] in directory.employees
    for cid in case["expected_clauses"]:
        assert cid in clauses, cid
    action = case.get("expected_action")
    if action:
        for cid in action["clause_any"]:
            assert cid in clauses, cid
        model = FIELD_MODELS[ActionKind(action["action"])]
        assert set(action["match"]) <= set(model.model_fields)
        if "approver_id" in action["match"]:
            assert action["match"]["approver_id"] in directory.employees
    vendor = case["key_facts"].get("vendor")
    if vendor:
        assert directory.is_known_vendor(vendor) or vendor in UNKNOWN_VENDORS


@pytest.mark.parametrize(
    "case",
    [c for c in GOLDEN if c["type"] == "action"],
    ids=[c["id"] for c in GOLDEN if c["type"] == "action"],
)
def test_golden_actions_are_voice_confirmable(case, directory):
    """Every gold action must be MEDIUM tier, or the demo would ask the user for the impossible."""
    a = case["expected_action"]
    kind = ActionKind(a["action"])
    if kind is ActionKind.LOG_SPEND_EXCEPTION:
        fields = FIELD_MODELS[kind](**_spend(a["match"]["vendor"], a["match"]["amount_inr"]))
        tier = directory.tier_rule(kind, fields, directory.employee(case["employee_id"]))
        assert tier is Tier.MEDIUM


def test_golden_procurement_escalations_match_reporting_line(directory):
    for cid in ("G36", "G37", "G38"):
        case = next(c for c in GOLDEN if c["id"] == cid)
        m = case["expected_action"]["match"]
        approver = directory.approver_for(case["employee_id"], m["amount_inr"])
        assert approver["id"] == m["approver_id"], cid


# ---------------------------------------------------------------- offline retrieval floor


def test_lexical_retrieval_recall_floor():
    """The offline index must find at least one expected clause in the top 5 for most cases.
    The embedding index (M3) is measured separately; this is the no-cloud fallback."""
    index = LexicalIndex()
    hits = 0
    for case in GOLDEN:
        query = case["question"] + " " + case.get("follow_up_reply", "")
        found = {h.clause.id for h in index.search(query, k=5)}
        hits += bool(found & set(case["expected_clauses"]))
    assert hits / len(GOLDEN) >= 0.75, hits


@pytest.mark.parametrize(
    "case",
    [c for c in GOLDEN if c["type"] == "follow_up"],
    ids=[c["id"] for c in GOLDEN if c["type"] == "follow_up"],
)
def test_missing_fact_is_flagged_by_the_expected_clauses(case):
    """For every follow-up case, the rule that decides it names the fact the user left out."""
    from app.policy.facts import facts_for

    assert case["missing_fact"] in facts_for(case["expected_clauses"]), case["id"]


def test_complete_fields_fills_only_safe_defaults(directory):
    se = directory.complete_fields(
        "log_spend_exception", {"vendor": "Deccan Hydraulics", "amount_inr": 1}
    )
    assert se["category"] == "hydraulic spares" and se["amount_inr"] == 1
    ct = directory.complete_fields(
        "file_compliance_ticket", {"clause_id": "DSH-3.1", "summary": "x"}
    )
    assert ct["category"] == "data_sharing" and ct["severity"] == "medium"
    kept = directory.complete_fields(
        "file_compliance_ticket", {"clause_id": "DSH-3.1", "severity": "high"}
    )
    assert kept["severity"] == "high"
    ar = directory.complete_fields("request_approval", {"amount_inr": 5})
    assert ar == {"amount_inr": 5}
    ar = directory.complete_fields("request_approval", {"subject": "Tooling invoice"})
    assert ar["summary"] == "Tooling invoice"


def test_third_exception_in_a_quarter_goes_to_an_approver(directory):
    """PRC-4.4 from the live register: two logged this quarter, the third needs a director."""
    from app.gate import ConfirmationGate, MemoryAudit, MemoryStore, Outcome

    store = MemoryStore()
    now = 1796471853.0  # 5 Dec 2026, Q4
    d = directory.with_store(store, clock=lambda: now)
    gate = ConfirmationGate(
        store, MemoryAudit(), get_employee=d.employee, tier_rule=d.tier_rule, clock=lambda: now
    )
    fields = {
        "vendor": "Deccan Hydraulics",
        "amount_inr": 60000,
        "category": "hydraulic spares",
        "justification": "Line down",
        "clause_id": "PRC-4.2",
    }
    for i in range(2):
        more = {**fields, "amount_inr": 60000 + i}
        p = gate.propose(f"S{i}", "E101", "log_spend_exception", more)
        gate.mark_read_back(f"S{i}", p.action_id)
        assert gate.on_user_transcript(f"S{i}", "confirm").outcome is Outcome.COMMITTED
    assert d.employee_view("E101")["exceptions_left_this_quarter"] == 0
    third = gate.propose("S9", "E101", "log_spend_exception", {**fields, "amount_inr": 60009})
    assert third.outcome is Outcome.NEEDS_APPROVER
    assert len(store.records()) == 2


def test_exception_count_is_per_quarter_and_per_person(directory):
    from app.policy.directory import exceptions_logged

    q4 = 1796471853.0  # 5 Dec 2026
    rec = {"employee_id": "E101", "kind": "log_spend_exception", "status": "logged"}
    rows = [
        {**rec, "committed_at": q4 - 86400},
        {**rec, "committed_at": 1790000000.0},  # 22 Sep 2026, Q3
        {**rec, "employee_id": "E103", "committed_at": q4},
    ]
    assert exceptions_logged(rows, "E101", q4) == 1


def test_seed_tells_the_prc_4_4_story():
    """Meera (E103) has used both exceptions this quarter in the seed; Shashikant (E101) has one."""
    import json

    from app.config import ROOT

    seed = json.loads((ROOT / "data" / "seed.json").read_text(encoding="utf-8"))["records"]

    def used(emp):
        return [r for r in seed if r["employee_id"] == emp and r["kind"] == "log_spend_exception"]

    assert len(used("E103")) == 2
    assert len(used("E101")) == 1  # the demo's next exception is Shashikant's second


def test_demo_sequence_second_exception_logs_third_goes_to_ravi():
    """The demo from a clean reset: Shashikant Dev (E101) logs SE-0103, their second this quarter;
    a third exception is refused and routed to their director under PRC-4.4."""
    from app.gate import ConfirmationGate, MemoryAudit, MemoryStore, Outcome
    from app.policy.directory import load_directory
    from app.store.seed import reset_and_seed

    store = MemoryStore()
    reset_and_seed(store)
    now = 1796471853.0  # 5 Dec 2026, the same quarter as the seed
    d = load_directory().with_store(store, clock=lambda: now)
    gate = ConfirmationGate(
        store, MemoryAudit(), get_employee=d.employee, tier_rule=d.tier_rule,
        escalation_note=d.escalation_note, clock=lambda: now,
    )  # fmt: skip
    assert d.employee_view("E101")["exceptions_left_this_quarter"] == 1
    fields = {
        "vendor": "Deccan Hydraulics", "amount_inr": 240000, "category": "hydraulic spares",
        "justification": "Press line 2 is down", "clause_id": "PRC-4.2",
    }  # fmt: skip
    p = gate.propose("S1", "E101", "log_spend_exception", fields)
    gate.mark_read_back("S1", p.action_id)
    done = gate.on_user_transcript("S1", "Confirm.")
    assert (done.outcome, done.reference) == (Outcome.COMMITTED, "SE-0103")
    third = gate.propose("S1", "E101", "log_spend_exception", {**fields, "amount_inr": 220000})
    assert third.outcome is Outcome.NEEDS_APPROVER
    assert "PRC-4.4" in third.message and "Ravi Menon" in third.message
    assert [r["reference"] for r in store.records() if r["employee_id"] == "E101"] == [
        "SE-0102",
        "SE-0103",
    ]


@pytest.mark.parametrize(
    "employee,fields,approver,clause",
    [
        # G36: above Shashikant's ceiling -> next approver up with a high enough limit
        ("E101", {"subject": "Brightline Tools invoice", "amount_inr": 420000}, "E201", "PRC-5.1"),
        # G39: high-risk vendor -> CFO, whatever the model said
        ("E101", {"subject": "Zentrix Fasteners order", "amount_inr": 40000,
                  "approver_id": "E201", "clause_id": "PRC-2.6"}, "E301", "PRC-3.4"),
        # G38: above 25 lakh -> CFO
        ("E201", {"subject": "Kaveri Castings order", "amount_inr": 3000000}, "E301", "PRC-5.2"),
        # G37: exceptions used up -> a director
        ("E103", {"subject": "Kaveri Castings order", "amount_inr": 220000}, "E202", "PRC-4.4"),
        # G40: EU data transfer -> DPO
        ("E104", {"subject": "EU data to India", "clause_id": "DSH-5.2"}, "E302", "DSH-5.2"),
    ],
)  # fmt: skip
def test_approver_is_set_by_policy_not_by_the_model(directory, employee, fields, approver, clause):
    out = directory.complete_fields(
        "request_approval", {"summary": "x", "approver_id": "E999", **fields}, employee
    )
    assert (out["approver_id"], out["clause_id"]) == (approver, clause)


def test_needs_approver_note_names_reason_and_person(directory):
    from app.gate.actions import ActionKind, SpendExceptionFields

    f = SpendExceptionFields(
        vendor="Kaveri Castings", amount_inr=220000, category="castings",
        justification="Line stops", clause_id="PRC-4.2",
    )  # fmt: skip
    note = directory.escalation_note("E103", ActionKind.LOG_SPEND_EXCEPTION, f)
    assert "PRC-4.4" in note.for_model and "E202" in note.for_model
    assert "PRC-4.4" in note.for_user and "Kavita Shah" in note.for_user
    assert "E202" not in note.for_user
