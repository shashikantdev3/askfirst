"""No demo line and no test answer is hidden in what the models are told."""

import ast
import inspect
import json
import re

from app.agents import enterprise, summariser
from app.config import ROOT
from app.live import prompt
from app.policy.corpus import load_clauses
from app.policy.directory import load_directory
from tests.test_live_session import Harness, RuleBrain, run

DEMO_CLAUSES = {"PRC-4.1", "PRC-4.2", "PRC-4.4", "PRC-5.1"}


def language_test_clauses() -> set[str]:
    """Read from the source: the harness itself needs numpy, which CI does not install."""
    tree = ast.parse((ROOT / "eval" / "run_language_eval.py").read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.Assign) and node.targets[0].id == "CLAUSES":
            return {c for ids in ast.literal_eval(node.value).values() for c in ids}
    raise AssertionError("CLAUSES not found")


def told() -> dict[str, str]:
    """Everything fixed that a model reads. The policies and the vendor list are added to the voice
    prompt as data, complete, so they single nothing out."""

    async def tool_docs():
        async with Harness(RuleBrain()) as h:
            return {f"voice tool {n}": f.__doc__ for n, f in h.session.tools().items()}

    docs = run(tool_docs())
    for name in ("search_policy", "get_employee", "propose_action"):
        docs[f"text tool {name}"] = inspect.getdoc(getattr(enterprise.EnterpriseTools, name))
    return docs | {
        "voice": prompt.INSTRUCTION,
        "voice policies": prompt.POLICY_BLOCK,
        "voice last word": prompt.LAST_WORD,
        "text agent": enterprise.TEXT_INSTRUCTION,
        "text agent summariser": enterprise.SUMMARISER_INSTRUCTION,
        "summariser": summariser.INSTRUCTION,
    }


def used_clauses() -> set[str]:
    used = DEMO_CLAUSES | language_test_clauses()
    for line in (ROOT / "eval" / "golden.jsonl").read_text(encoding="utf-8").splitlines():
        case = json.loads(line)
        used |= set(case["expected_clauses"])
        used |= set((case.get("expected_action") or {}).get("clause_any", []))
    return used


def test_example_clauses_are_real_but_in_no_demo_or_test():
    real, tested = {c.id for c in load_clauses()}, used_clauses()
    for where, text in told().items():
        for prefix, number in re.findall(r"\b(PRC|DSH|TRV)[ -](\d+\.\d+)", text):
            clause = f"{prefix}-{number}"
            assert clause in real, (where, clause)
            assert clause not in tested, (where, clause)


def test_no_person_vendor_or_amount_from_the_demo_or_tests():
    d = load_directory()
    names = [n.lower() for n in d.vendors] + [e["name"].lower() for e in d.employees.values()]
    amounts = ("230000", "240000", "220000", "420000", "2.3 lakh", "2.4 lakh", "2.2 lakh")
    scene = ("press line", "hydraulic", "mould", "line ruk", "stoppage", "se-0103", "ar-0021")
    for where, text in told().items():
        low = text.lower()
        for word in (*names, *d.employees, *amounts, *scene):
            assert word.lower() not in low, (where, word)
