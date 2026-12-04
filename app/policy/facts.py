"""Missing-fact detection: which facts a policy rule needs before it can be applied.

search_policy returns, with the clauses, the facts those clauses depend on. The agent compares
them with what the user said and asks for one that is missing. Keeping this table in code makes
"ask instead of guess" testable (tests/test_policy_data.py) rather than a prompt hope.
"""

from __future__ import annotations

from collections.abc import Iterable

# clause id prefix -> facts needed to apply it, with the question to ask
FACTS: dict[str, dict[str, str]] = {
    "PRC-2": {"amount": "What is the amount?", "vendor": "Which vendor is it?"},
    "PRC-3.2": {"vendor": "Which vendor is it?"},
    "PRC-3.3": {
        "amount": "What is the amount?",
        "sole_source": "Is this the only possible vendor?",
    },
    "PRC-3.4": {"vendor": "Which vendor is it?"},
    "PRC-4": {
        "amount": "What is the amount?",
        "vendor": "Which vendor is it?",
        "reason": "Why is it urgent: a line stoppage, a safety risk, or a delivery due "
        "within 7 days?",
    },
    "PRC-5": {"amount": "What is the amount?"},
    "PRC-6.2": {"advance_percent": "What share of the order is paid in advance?"},
    "DSH-2": {
        "data_class": "What kind of data is it?",
        "recipient": "Who would receive it, and do they have a signed NDA?",
    },
    "DSH-3": {"data_class": "What kind of data was it?"},
    "DSH-4": {"data_class": "What kind of data is it?"},
    "DSH-5": {"region": "Are the people in the data in the EU, and where would it be stored?"},
    "TRV-2": {"city": "Which city are you travelling to?"},
    "TRV-3.1": {"destination": "Where are you travelling to?"},
    "TRV-3.2": {"destination": "Where are you travelling to?"},
    "TRV-3.3": {"flight_duration": "How long is the flight?"},
    "TRV-4.1": {"city": "Which city is the hotel in?"},
}


def facts_for(clause_ids: Iterable[str]) -> dict[str, str]:
    """Facts needed by these clauses, most specific rule first, without duplicates."""
    out: dict[str, str] = {}
    for cid in clause_ids:
        keys = sorted(
            (k for k in FACTS if cid == k or cid.startswith(k + ".")), key=len, reverse=True
        )
        for key in keys:
            for fact, question in FACTS[key].items():
                out.setdefault(fact, question)
    return out
