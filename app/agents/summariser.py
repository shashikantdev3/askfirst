"""Case-summariser agent: writes the summary an approver reads.

It runs after a request has been submitted, off the voice path, so it adds no latency to the
conversation. It only restates facts it is given (request fields, requester, clause text); it does
not recommend approve or reject. The template summariser is the offline fallback and is written
first, so an approver always sees a summary even if the model call fails.
"""

from __future__ import annotations

import json
import logging
import os
from typing import Any, Protocol

from app.gate.numbers import format_inr, rupees_in_words

log = logging.getLogger(__name__)

INSTRUCTION = """\
You write the case summary an approver reads before deciding. Use only the facts in the JSON
you are given: the request, the requester, the clauses. Write 2 or 3 plain sentences, under 70
words: who asks for what and why, the amount in lakh and digits, which clause sends it to this
approver and why the requester cannot decide it alone, and any risk flag (high-risk vendor,
unapproved vendor, exceptions already used, EU personal data). Do not recommend approving or
rejecting. Do not invent facts. If a fact is missing, leave it out. Refer to people by name
or as "they", never "he" or "she"."""


class Summariser(Protocol):
    name: str

    async def summarise(self, case: dict[str, Any]) -> str: ...


def build_case(
    record: dict[str, Any],
    requester: dict[str, Any] | None,
    clauses: list[dict[str, Any]],
    vendor: dict[str, Any] | None,
) -> dict[str, Any]:
    return {
        "reference": record["reference"],
        "request": record["fields"],
        "requester": {
            k: (requester or {}).get(k)
            for k in (
                "id",
                "name",
                "title",
                "role",
                "approval_limit_inr",
                "exception_ceiling_inr",
                "exceptions_used_this_quarter",
            )
        },
        "vendor": vendor,
        "clauses": clauses,
    }


def vertex_kwargs(location: str) -> dict[str, Any]:
    """Client settings for a text model on Vertex AI in its own region, whatever the process
    environment says (the voice server, Agent Engine and the eval scripts all differ)."""
    from app.config import load_settings

    out: dict[str, Any] = {"vertexai": True, "location": location}
    project = load_settings().project or os.environ.get("GOOGLE_CLOUD_PROJECT")
    if project:
        out["project"] = project
    return out


class TemplateSummariser:
    name = "template"

    async def summarise(self, case: dict[str, Any]) -> str:
        req, who = case["request"], case["requester"]
        amount = req.get("amount_inr")
        money = f" for {rupees_in_words(amount)} (Rs {format_inr(amount)})" if amount else ""
        first = f"{who.get('name') or 'The requester'} asks{money}: {req['subject']}."
        why = ""
        if amount and who.get("exception_ceiling_inr"):
            if amount > who["exception_ceiling_inr"]:
                why = (
                    f" That is above their exception ceiling of Rs "
                    f"{format_inr(who['exception_ceiling_inr'])}, so clause "
                    f"{req['clause_id']} sends it to an approver."
                )
            else:
                why = f" Clause {req['clause_id']} requires an approver for this case."
        else:
            why = f" Clause {req['clause_id']} requires an approver for this case."
        flags = []
        vendor = case.get("vendor") or {}
        if vendor.get("risk") == "high":
            flags.append(f"{vendor['name']} is flagged high risk")
        if (who.get("exceptions_used_this_quarter") or 0) >= 2:
            flags.append("the requester has used both spend exceptions this quarter")
        risk = f" Flags: {'; '.join(flags)}." if flags else ""
        return first + why + risk


class GeminiSummariser:
    """An ADK LlmAgent on a cheap text model (Vertex AI, ADC)."""

    name = "case-summariser agent"

    def __init__(self, model: str, location: str | None = None) -> None:
        from google.adk.agents import LlmAgent
        from google.adk.models import Gemini
        from google.adk.runners import Runner
        from google.adk.sessions import InMemorySessionService

        # Its own region: the text models are not served in every region the Live model is.
        llm = Gemini(model=model, client_kwargs=vertex_kwargs(location)) if location else model
        self.agent = LlmAgent(
            name="case_summariser",
            model=llm,
            instruction=INSTRUCTION,
            description="Writes neutral approval-case summaries.",
        )
        self.runner = Runner(
            app_name="askfirst_summariser",
            agent=self.agent,
            session_service=InMemorySessionService(),
            auto_create_session=True,
        )

    async def summarise(self, case: dict[str, Any]) -> str:
        from google.genai import types

        message = types.Content(
            role="user",
            parts=[types.Part.from_text(text=json.dumps(case, ensure_ascii=False, default=str))],
        )
        text = ""
        async for event in self.runner.run_async(
            user_id="approver", session_id=case["reference"], new_message=message
        ):
            if event.content and event.content.parts and event.is_final_response():
                text = "".join(p.text or "" for p in event.content.parts)
        if not text.strip():
            raise RuntimeError("empty summary")
        return text.strip()
