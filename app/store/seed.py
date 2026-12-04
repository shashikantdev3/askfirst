"""Seeded demo reset: clear pending actions and records, then load data/seed.json."""

from __future__ import annotations

import json
from pathlib import Path

from app.config import ROOT

SEED = ROOT / "data" / "seed.json"


def load_seed(path: Path = SEED) -> list[dict]:
    return json.loads(path.read_text(encoding="utf-8"))["records"]


def reset_and_seed(store, audit=None, path: Path = SEED) -> int:
    store.reset()
    if audit is not None:
        audit.reset()
    records = load_seed(path)
    for record in records:
        store.put_record(record)
    return len(records)
