"""Seed data, the document store, the BigQuery row shape and the case summariser. No cloud."""

import asyncio
import json

from app.agents.summariser import TemplateSummariser, build_case
from app.policy.directory import load_directory
from app.store.cloud import BigQueryAudit
from app.store.docstore import DocStore, MemoryDB
from app.store.seed import load_seed, reset_and_seed


def test_seed_matches_employee_exception_counts():
    d = load_directory()
    used = {}
    for r in load_seed():
        if r["kind"] == "log_spend_exception":
            used[r["employee_id"]] = used.get(r["employee_id"], 0) + 1
            emp = d.employee(r["employee_id"])
            assert r["fields"]["amount_inr"] <= emp["exception_ceiling_inr"]
            assert d.is_known_vendor(r["fields"]["vendor"])
    for emp_id, emp in d.employees.items():
        assert used.get(emp_id, 0) == emp["exceptions_used_this_quarter"], emp_id


def test_docstore_seed_moves_counters():
    store = DocStore(MemoryDB())
    assert reset_and_seed(store) == 5
    assert store.get_record("SE-0102")["employee_id"] == "E101"
    assert store.db.get(store.c_counters, "SE") == {"value": 102}


def test_bigquery_row_shape_keeps_unknown_keys_in_details():
    row = BigQueryAudit.to_row(
        {
            "ts": 1.0,
            "event": "commit",
            "outcome": "committed",
            "session_id": "S",
            "source": "user_audio_transcription",
            "utterance": "confirm",
            "tier": "medium",
        }
    )
    assert row["event"] == "commit" and row["tier"] == "medium"
    assert json.loads(row["details"]) == {"utterance": "confirm"}
    assert set(row) == {n for n, _ in BigQueryAudit.SCHEMA}


def test_template_summary_flags_risk():
    d = load_directory()
    record = {
        "reference": "AR-0099",
        "employee_id": "E101",
        "fields": {
            "approver_id": "E301",
            "subject": "Fasteners from Zentrix Fasteners",
            "summary": "Small order",
            "amount_inr": 40000,
            "clause_id": "PRC-3.4",
        },
    }
    case = build_case(
        record,
        d.employee("E101"),
        d.vendor_exact("Zentrix Fasteners"),
    )
    text = asyncio.run(TemplateSummariser().summarise(case))
    assert "Shashikant Dev" in text and "forty thousand rupees" in text
    assert "high-risk vendor" in text
    reason = d.reason_for("E101", record["fields"])
    assert reason == "Zentrix Fasteners is a high-risk vendor (clause PRC-3.4)."
    assert "approve" not in text.lower().replace("approver", "")  # no recommendation
