"""Google Cloud adapters: Firestore as a DocDB, BigQuery as the audit sink.

Imported only when ASKFIRST_STORE=firestore or ASKFIRST_AUDIT=bigquery. Credentials come from
Application Default Credentials; no keys. These thin wrappers are exercised by the cloud smoke
test (tests/test_cloud_smoke.py, skipped unless ASKFIRST_CLOUD_TESTS=1).
"""

from __future__ import annotations

import json
import logging
import queue
import threading
import time
from collections import deque
from typing import Any

log = logging.getLogger(__name__)


class FirestoreDB:
    def __init__(self, project: str | None = None, database: str = "(default)") -> None:
        from google.cloud import firestore

        self._fs = firestore
        self.client = firestore.Client(project=project or None, database=database)

    def get(self, coll, doc_id):
        snap = self.client.collection(coll).document(doc_id).get()
        return snap.to_dict() if snap.exists else None

    def set(self, coll, doc_id, data):
        self.client.collection(coll).document(doc_id).set(data)

    def where(self, coll, field, value):
        from google.cloud.firestore_v1.base_query import FieldFilter

        q = self.client.collection(coll).where(filter=FieldFilter(field, "==", value))
        return [s.to_dict() for s in q.stream()]

    def all(self, coll):
        return [s.to_dict() for s in self.client.collection(coll).stream()]

    def transaction(self, fn):
        client, fs = self.client, self._fs

        class _Txn:
            def __init__(self, tx):
                self.tx = tx

            def get(self, coll, doc_id):
                snap = client.collection(coll).document(doc_id).get(transaction=self.tx)
                return snap.to_dict() if snap.exists else None

            def set(self, coll, doc_id, data):
                self.tx.set(client.collection(coll).document(doc_id), data)

        @fs.transactional
        def run(tx):
            return fn(_Txn(tx))

        return run(client.transaction())

    def clear(self, coll):
        for snap in self.client.collection(coll).stream():
            snap.reference.delete()


class BigQueryAudit:
    """Audit rows go to BigQuery in the background; the last rows stay in memory for the debug
    view, so the page never waits on BigQuery and a BigQuery hiccup never blocks a commit."""

    SCHEMA = [
        ("ts", "TIMESTAMP"),
        ("event", "STRING"),
        ("outcome", "STRING"),
        ("session_id", "STRING"),
        ("source", "STRING"),
        ("action_id", "STRING"),
        ("kind", "STRING"),
        ("reference", "STRING"),
        ("tier", "STRING"),
        ("employee_id", "STRING"),
        ("fields_hash", "STRING"),
        ("reply", "STRING"),
        ("text", "STRING"),
        ("details", "JSON"),
    ]

    def __init__(
        self,
        project: str,
        dataset: str,
        table: str = "audit_log",
        location: str = "asia-south1",
        keep: int = 500,
    ) -> None:
        from google.cloud import bigquery

        self.bq = bigquery
        self.client = bigquery.Client(project=project or None, location=location)
        self.table_id = f"{self.client.project}.{dataset}.{table}"
        self.recent: deque[dict[str, Any]] = deque(maxlen=keep)
        self.q: queue.Queue[dict[str, Any] | None] = queue.Queue()
        self._lock = threading.Lock()
        threading.Thread(target=self._writer, daemon=True, name="bq-audit").start()

    def ensure_table(self) -> None:
        bq = self.bq
        dataset_id = self.table_id.rsplit(".", 1)[0]
        self.client.create_dataset(bq.Dataset(dataset_id), exists_ok=True)
        schema = [bq.SchemaField(n, t) for n, t in self.SCHEMA]
        table = bq.Table(self.table_id, schema=schema)
        table.time_partitioning = bq.TimePartitioning(field="ts")
        self.client.create_table(table, exists_ok=True)

    @classmethod
    def to_row(cls, row: dict[str, Any]) -> dict[str, Any]:
        known = {n for n, _ in cls.SCHEMA} - {"details", "ts"}
        out = {k: (None if row.get(k) is None else str(row[k])) for k in known}
        out["ts"] = row.get("ts", time.time())
        extra = {k: v for k, v in row.items() if k not in known and k != "ts"}
        out["details"] = json.dumps(extra, default=str) if extra else None
        return out

    def append(self, row: dict[str, Any]) -> None:
        with self._lock:
            self.recent.append(dict(row))
        self.q.put(self.to_row(row))

    def rows(self) -> list[dict[str, Any]]:
        with self._lock:
            return list(self.recent)

    def reset(self) -> None:
        with self._lock:
            self.recent.clear()  # the BigQuery history is kept: it is the audit trail

    def _writer(self) -> None:
        while True:
            batch = [self.q.get()]
            time.sleep(0.5)
            while not self.q.empty() and len(batch) < 200:
                batch.append(self.q.get_nowait())
            try:
                errors = self.client.insert_rows_json(self.table_id, batch)
                if errors:
                    log.error("audit insert errors: %s", errors[:3])
            except Exception:
                log.exception("audit insert failed; %d rows kept in memory only", len(batch))
