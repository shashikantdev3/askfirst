"""Measured cost per conversation from real usage metadata in an eval results file.

    uv run python eval/cost.py eval/results/noise-live-<stamp>.jsonl

Prices: gemini-3.8-live list prices on Vertex AI, USD per 1M tokens, checked 2026-12-05
(docs/decisions.md). Thinking tokens are counted at the text-output rate (assumption: the page
does not list a separate rate). Each usage event is one model response, so they are summed.
"""

from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

PRICE = {"text_in": 0.75, "audio_in": 3.00, "text_out": 4.50, "audio_out": 12.00}
USD_TO_INR = 85.0  # assumption for display only


def tokens(usage_events: list[dict]) -> Counter:
    c: Counter = Counter()
    for u in usage_events:
        for d in u.get("prompt_tokens_details", []):
            c["audio_in" if d.get("modality") == "AUDIO" else "text_in"] += d.get("token_count", 0)
        for d in u.get("candidates_tokens_details", []):
            c["audio_out" if d.get("modality") == "AUDIO" else "text_out"] += d.get(
                "token_count", 0
            )
        c["text_out"] += u.get("thoughts_token_count", 0)
    return c


def usd(c: Counter) -> float:
    return sum(c[k] * PRICE[k] for k in PRICE) / 1_000_000


def main(path: str) -> int:
    rows = [json.loads(line) for line in Path(path).read_text(encoding="utf-8").splitlines()]
    rows = [r for r in rows if r.get("usage")]
    if not rows:
        print("no usage data")
        return 1
    per = [tokens(r["usage"]) for r in rows]
    total = sum(per, Counter())
    n = len(per)
    avg_usd = usd(total) / n
    print(f"{n} conversations with usage data")
    for k in PRICE:
        print(f"  avg {k:9}: {total[k] / n:8.0f} tokens")
    print(
        f"  avg cost   : USD {avg_usd:.4f} (about Rs {avg_usd * USD_TO_INR:.2f}) per conversation"
    )
    print(f"  total cost : USD {usd(total):.3f} for this run")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
