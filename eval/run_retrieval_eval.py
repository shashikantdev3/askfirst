"""Retrieval only: does the search put the right clause first? BM25 against Agent Search.

    uv run --extra cloud python eval/run_retrieval_eval.py

For each of the 40 golden cases the query is what the agent would search with: the user's
question, plus the follow-up answer or reason when the case has one. A hit is any of the case's
expected clause ids. Reported per index: top-1, top-3 and mean reciprocal rank over the top 5.
Agent Search runs without its BM25 fallback, so its own result is measured. About 80 search
queries in all, inside Agent Search's free 10,000 a month.
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.config import load_settings  # noqa: E402
from app.policy.agent_search import AgentSearchIndex  # noqa: E402
from app.policy.search import HybridIndex, LexicalIndex  # noqa: E402
from eval.make_audio import ALL_TYPES, cases  # noqa: E402

RESULTS = ROOT / "eval" / "results"


def query_for(c: dict) -> str:
    extra = c.get("follow_up_reply") or c.get("answer_if_asked") or ""
    return f"{c['question']} {extra}".strip()


def score(ids: list[str], expected: list[str]) -> dict:
    rank = next((i for i, x in enumerate(ids[:5]) if x in expected), None)
    return {
        "top1": rank == 0,
        "top3": rank is not None and rank < 3,
        "rr": 0.0 if rank is None else 1 / (rank + 1),
        "ids": ids[:5],
    }


def main() -> int:
    settings = load_settings()
    bm25 = LexicalIndex()
    agent = AgentSearchIndex(settings.project, strict=True)
    hybrid = HybridIndex(bm25, AgentSearchIndex(settings.project, strict=True))
    indexes = {"BM25 (in process)": bm25, "Agent Search": agent, "Hybrid (RRF of both)": hybrid}
    rows = []
    for c in cases(ALL_TYPES, langs=("en", "hinglish")):
        q = query_for(c)
        row = {"case": c["id"], "type": c["type"], "query": q, "expected": c["expected_clauses"]}
        for name, index in indexes.items():
            try:
                ids = [h.clause.id for h in index.search(q, k=5)]
            except Exception as exc:  # recorded, never hidden
                ids, row[f"{name} error"] = [], f"{type(exc).__name__}: {exc}"
            row[name] = score(ids, c["expected_clauses"])
        rows.append(row)
    lines = [
        "| Index | Cases | Expected clause first | Expected clause in top 3 | MRR (top 5) |",
        "|---|---|---|---|---|",
    ]
    for name in indexes:
        n = len(rows)
        t1 = sum(r[name]["top1"] for r in rows)
        t3 = sum(r[name]["top3"] for r in rows)
        mrr = sum(r[name]["rr"] for r in rows) / n
        lines.append(f"| {name} | {n} | {t1}/{n} | {t3}/{n} | {mrr:.2f} |")
    md = "\n".join(lines)
    RESULTS.mkdir(parents=True, exist_ok=True)
    name = f"retrieval-{time.strftime('%Y%m%d-%H%M%S')}"
    (RESULTS / f"{name}.jsonl").write_text(
        "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8"
    )
    (RESULTS / f"{name}.md").write_text(md + "\n", encoding="utf-8")
    print(md)
    return 0


if __name__ == "__main__":
    sys.exit(main())
