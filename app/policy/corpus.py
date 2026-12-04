"""Load the synthetic policies into clause-level records with stable ids.

The Markdown files in policies/ are the source of truth. Each clause is a paragraph that starts
with its bold id, for example **PRC-4.2**.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from app.config import ROOT

POLICY_DIR = ROOT / "policies"
CLAUSE_RE = re.compile(r"^\*\*(?P<id>[A-Z]{2,4}-\d+(?:\.\d+)*)\*\*\s+(?P<text>.+)$")
SECTION_RE = re.compile(r"^##\s+(?P<title>.+)$")


@dataclass(frozen=True)
class Clause:
    id: str
    policy_id: str
    policy_title: str
    version: str
    section: str
    text: str
    source: str

    def citation(self) -> str:
        return f"{self.policy_title} v{self.version}, clause {self.id}"

    def to_dict(self) -> dict:
        return {
            "clause_id": self.id,
            "policy": self.policy_title,
            "version": self.version,
            "section": self.section,
            "text": self.text,
        }


def _front_matter(text: str) -> tuple[dict[str, str], str]:
    if not text.startswith("---"):
        return {}, text
    _, head, body = text.split("---", 2)
    meta = {}
    for line in head.strip().splitlines():
        key, _, value = line.partition(":")
        meta[key.strip()] = value.strip().strip('"')
    return meta, body


def parse_policy(path: Path) -> list[Clause]:
    meta, body = _front_matter(path.read_text(encoding="utf-8"))
    clauses: list[Clause] = []
    section = ""
    for line in body.splitlines():
        line = line.strip()
        if m := SECTION_RE.match(line):
            section = m["title"]
        elif m := CLAUSE_RE.match(line):
            clauses.append(
                Clause(
                    id=m["id"],
                    policy_id=meta["policy_id"],
                    policy_title=meta["title"],
                    version=meta.get("version", ""),
                    section=section,
                    text=m["text"].strip(),
                    source=path.name,
                )
            )
    return clauses


@lru_cache(maxsize=1)
def load_clauses(policy_dir: Path = POLICY_DIR) -> tuple[Clause, ...]:
    clauses: list[Clause] = []
    for path in sorted(policy_dir.glob("*.md")):
        clauses.extend(parse_policy(path))
    ids = [c.id for c in clauses]
    dupes = {i for i in ids if ids.count(i) > 1}
    if dupes:
        raise ValueError(f"duplicate clause ids: {sorted(dupes)}")
    return tuple(clauses)


def clause_by_id() -> dict[str, Clause]:
    return {c.id: c for c in load_clauses()}
