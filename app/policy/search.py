"""Clause search.

LexicalIndex (BM25) needs no cloud and is used in tests, CI and as a fallback. The embedding
index (Vertex AI embeddings, M3) sits behind the same `search(query, k)` interface; HybridIndex
merges both so a demo never depends on one of them alone.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol

from app.policy.corpus import Clause, load_clauses

STOP = frozenset(
    [
        "a",
        "an",
        "the",
        "and",
        "or",
        "of",
        "to",
        "in",
        "on",
        "for",
        "is",
        "are",
        "be",
        "by",
        "with",
        "at",
        "from",
        "as",
        "it",
        "this",
        "that",
        "can",
        "i",
        "we",
        "you",
        "my",
        "our",
        "me",
        "do",
        "does",
        "did",
        "will",
        "would",
        "should",
        "may",
        "must",
        "if",
        "any",
        "all",
        "not",
        "no",
        "per",
        "than",
        "then",
        "there",
        "their",
        "its",
        "into",
        "up",
        "out",
        "about",
        "what",
        "which",
        "who",
        "how",
        "when",
        "where",
    ]
)
# Small domain synonym map so lexical search copes with how people speak.
SYNONYMS = {
    "invoice": ["purchase", "po"],
    "bill": ["purchase", "invoice"],
    "order": ["purchase", "po"],
    "buy": ["purchase"],
    "lakh": ["limit"],
    "exceed": ["above", "exception"],
    "over": ["above"],
    "urgent": ["exception", "stoppage"],
    "breakdown": ["stoppage", "production"],
    "down": ["stoppage"],
    "leaked": ["wrong", "breach"],
    "sent": ["shared", "wrong"],
    "emailed": ["shared", "email"],
    "mailed": ["shared", "email"],
    "file": ["data"],
    "files": ["data"],
    "drawing": ["drawings"],
    "drawings": ["restricted"],
    "phone": ["personal", "device"],
    "laptop": ["personal", "device"],
    "whatsapp": ["personal", "messaging"],
    "hotel": ["hotel", "night"],
    "flight": ["flights", "class"],
    "business": ["class"],
    "germany": ["eu"],
    "europe": ["eu"],
    "european": ["eu"],
    "gdpr": ["eu", "personal"],
    "customer": ["client"],
    "supplier": ["vendor"],
    "suppliers": ["vendor"],
    "new": ["onboarding"],
    "advance": ["advance"],
    "claim": ["claims"],
    "receipt": ["receipts"],
    "boss": ["manager"],
    "approve": ["approval", "limit"],
    "drinks": ["alcohol"],
    "drink": ["alcohol"],
    "report": ["breach", "ticket"],
    "most": ["limit", "approve"],
}

_WORD = re.compile(r"[a-z0-9]+")


def tokenize(text: str, expand: bool = False) -> list[str]:
    out: list[str] = []
    for raw in _WORD.findall(text.lower()):
        if raw in STOP:
            continue
        tok = raw[:-1] if len(raw) > 4 and raw.endswith("s") else raw
        out.append(tok)
        if expand:
            out.extend(SYNONYMS.get(raw, []))
    return out


@dataclass(frozen=True)
class Hit:
    clause: Clause
    score: float

    def to_dict(self) -> dict:
        return {**self.clause.to_dict(), "score": round(self.score, 3)}


class ClauseIndex(Protocol):
    def search(self, query: str, k: int = 5) -> list[Hit]: ...


class LexicalIndex:
    def __init__(self, clauses: Sequence[Clause] | None = None, k1: float = 1.4, b: float = 0.7):
        self.clauses = list(clauses if clauses is not None else load_clauses())
        self.k1, self.b = k1, b
        self.docs = [
            Counter(tokenize(f"{c.policy_title} {c.section} {c.text}")) for c in self.clauses
        ]
        self.lengths = [sum(d.values()) for d in self.docs]
        self.avg = sum(self.lengths) / max(len(self.lengths), 1)
        df: Counter[str] = Counter()
        for d in self.docs:
            df.update(d.keys())
        n = len(self.docs)
        self.idf = {t: math.log(1 + (n - f + 0.5) / (f + 0.5)) for t, f in df.items()}

    def search(self, query: str, k: int = 5) -> list[Hit]:
        q = Counter(tokenize(query, expand=True))
        scored = []
        for clause, doc, length in zip(self.clauses, self.docs, self.lengths, strict=True):
            s = 0.0
            for term, qf in q.items():
                tf = doc.get(term, 0)
                if not tf:
                    continue
                norm = (
                    tf * (self.k1 + 1) / (tf + self.k1 * (1 - self.b + self.b * length / self.avg))
                )
                s += self.idf.get(term, 0.0) * norm * (1 + 0.2 * (qf - 1))
            if s > 0:
                scored.append(Hit(clause, s))
        scored.sort(key=lambda h: (-h.score, h.clause.id))
        return scored[:k]


class HybridIndex:
    """Reciprocal-rank fusion of several indexes."""

    def __init__(self, *indexes: ClauseIndex, rrf_k: int = 60):
        self.indexes = indexes
        self.rrf_k = rrf_k

    def search(self, query: str, k: int = 5) -> list[Hit]:
        fused: dict[str, float] = {}
        clauses: dict[str, Clause] = {}
        for index in self.indexes:
            for rank, hit in enumerate(index.search(query, k=max(k * 2, 10))):
                fused[hit.clause.id] = fused.get(hit.clause.id, 0.0) + 1 / (self.rrf_k + rank + 1)
                clauses[hit.clause.id] = hit.clause
        ranked = sorted(fused.items(), key=lambda kv: (-kv[1], kv[0]))[:k]
        return [Hit(clauses[cid], score) for cid, score in ranked]
