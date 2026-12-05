"""Cloud smoke test for the stores: one action through the gate on Firestore, audit to BigQuery.

    uv run --extra cloud python eval/smoke_cloud.py

Uses a separate collection prefix (askfirst_smoke_) and cleans it up. Cost: a few Firestore
operations and one small BigQuery insert, inside the free tiers.
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.config import load_settings
from app.gate import ConfirmationGate, Outcome
from app.policy.directory import load_directory
from app.store.cloud import BigQueryAudit, FirestoreDB
from app.store.docstore import DocStore


def main() -> int:
    s = load_settings()
    d = load_directory()
    t0 = time.monotonic()
    store = DocStore(FirestoreDB(project=s.project), prefix="askfirst_smoke_")
    audit = BigQueryAudit(s.project, s.bigquery_dataset, location=s.live_location)
    audit.ensure_table()
    print(f"BigQuery table ready: {audit.table_id} ({time.monotonic() - t0:.1f}s)")
    gate = ConfirmationGate(
        store, audit, get_employee=d.employee, tier_rule=d.tier_rule, known_names=d.is_known_vendor
    )
    p = gate.propose(
        "SMOKE",
        "E101",
        "log_spend_exception",
        {
            "vendor": "Deccan Hydraulics",
            "amount_inr": 230000,
            "category": "spares",
            "justification": "smoke test",
            "clause_id": "PRC-4.2",
        },
    )
    assert p.outcome is Outcome.PROPOSED, p
    gate.mark_read_back("SMOKE", p.action_id)
    r = gate.on_user_transcript("SMOKE", "confirm")
    assert r.outcome is Outcome.COMMITTED, r
    again = gate.on_button_confirm("SMOKE", p.action_id, p.fields_hash)
    assert again.outcome is Outcome.ALREADY_COMMITTED, again
    print(f"Firestore commit ok: {r.reference}, idempotent ok ({time.monotonic() - t0:.1f}s)")
    store.reset()
    time.sleep(3)  # let the background writer flush the audit rows
    print(f"audit rows queued: {len(audit.rows())}; check BigQuery table {audit.table_id}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
