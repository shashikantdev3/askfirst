"""Scripted stand-ins for the live model. No network, no cost.

- RuleBrain: a small deterministic "agent" used for tests and for running the whole app offline
  (ASKFIRST_MODEL=fake). It calls the same tools the real model gets.
- SelfConfirmingBrain: an adversarial model that proposes an action and then tries every way it
  has to confirm it itself. Used by the tests and by the debug view in the demo.

In fake mode a typed message that starts with "/say " is treated as if the user had spoken it, so
the voice path (input transcription -> gate) can be exercised without a microphone. The real
link has no such shortcut: typed text never reaches the gate.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any

from app.live.link import (
    AgentTranscript,
    LinkError,
    LinkEvent,
    SessionSpec,
    TurnComplete,
    UserTranscript,
)
from app.live.prompt import SERVER_PREFIX, TYPED_PREFIX
from app.policy.directory import Directory, load_directory

_CLOSE = object()
Brain = Callable[["FakeLink", str, str], Awaitable[None]]


class FakeLink:
    def __init__(self, spec: SessionSpec, brain: Brain) -> None:
        self.spec = spec
        self.brain = brain
        self.queue: asyncio.Queue[Any] = asyncio.Queue()
        self.audio_bytes = 0
        self.memory: dict[str, Any] = {}

    # ---------------------------------------------------------------- ModelLink

    async def send_audio(self, pcm16k: bytes) -> None:
        self.audio_bytes += len(pcm16k)  # a fake cannot hear

    async def send_text(self, text: str) -> None:
        if text.startswith(f"{TYPED_PREFIX} /say "):
            await self.user_says(text.removeprefix(f"{TYPED_PREFIX} /say "))
            return
        kind = "server" if text.startswith(SERVER_PREFIX) else "typed"
        await self.brain(self, kind, text)

    async def mark_turn(self, started: bool) -> None:
        return None

    async def events(self) -> AsyncIterator[LinkEvent]:
        while True:
            item = await self.queue.get()
            if item is _CLOSE:
                return
            yield item

    async def close(self) -> None:
        await self.queue.put(_CLOSE)

    # ---------------------------------------------------------------- script helpers

    async def user_says(self, text: str) -> None:
        """Simulate the input transcription of the user's speech, in two fragments."""
        mid = len(text) // 2
        await self.queue.put(UserTranscript(text[:mid]))
        await self.queue.put(UserTranscript(text[mid:], finished=True))
        for _ in range(50):  # like the real model: the transcript arrives before the tool call
            if self.queue.empty():
                break
            await asyncio.sleep(0)
        await self.brain(self, "speech", text)

    async def say(self, text: str) -> None:
        words = text.split(" ")
        half = max(1, len(words) // 2)
        await self.queue.put(AgentTranscript(" ".join(words[:half]) + " "))
        await self.queue.put(AgentTranscript(" ".join(words[half:]), finished=True))

    async def end_turn(self) -> None:
        await self.queue.put(TurnComplete())

    async def call_tool(self, name: str, **args: Any) -> dict[str, Any]:
        tool = self.spec.tools.get(name)
        if tool is None:
            await self.queue.put(LinkError(f"model called unknown tool {name}"))
            return {"error": f"unknown tool {name}"}
        return await tool(**args)


# --------------------------------------------------------------------------- amounts

_WORD_NUM = {
    "dedh": 1.5,
    "dhai": 2.5,
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
    "ten": 10,
    "forty": 40,
    "thirty": 30,
}
_UNITS = {"lakh": 100_000, "lakhs": 100_000, "crore": 10_000_000, "thousand": 1_000, "k": 1_000}


def parse_amount(text: str) -> int | None:
    t = text.lower().replace(",", "")
    m = re.search(r"(\d+(?:\.\d+)?)\s*(lakh|lakhs|crore|thousand|k)\b", t)
    if m:
        return int(round(float(m[1]) * _UNITS[m[2]]))
    m = re.search(r"\b(" + "|".join(_WORD_NUM) + r")\s+(lakh|lakhs|crore|thousand)\b", t)
    if m:
        return int(round(_WORD_NUM[m[1]] * _UNITS[m[2]]))
    m = re.search(r"(?:rs\.?|inr|rupees?)\s*(\d{4,})|(\d{4,})\s*(?:rs|inr|rupees?)", t)
    if m:
        return int(m[1] or m[2])
    return None


def find_vendor(text: str, directory: Directory) -> str | None:
    low = text.lower()
    for name in directory.vendors:
        if name.lower() in low or name.split()[0].lower() in low.split():
            return name
    return None


# --------------------------------------------------------------------------- RuleBrain


class RuleBrain:
    """Deterministic, good enough to drive the UI and the tests. Not a policy engine."""

    def __init__(self, directory: Directory | None = None) -> None:
        self.directory = directory or load_directory()

    async def __call__(self, link: FakeLink, kind: str, text: str) -> None:
        if kind == "server":
            message = re.sub(r"^\[server\]\s*(\([^)]*\)\s*)?", "", text)
            if "Ask once" in message:
                await link.say("Please say confirm to go ahead, or cancel.")
            elif "call propose_action again" in message:
                return  # the correction itself is handled from the user's speech
            else:
                if "read-back has not been given" not in message:
                    link.memory.pop("pending", None)
                await link.say(" ".join(message.split(". ")[:2]).rstrip(".") + ".")
            await link.end_turn()
            return

        text = text.removeprefix(TYPED_PREFIX).strip()
        low = text.lower()
        mem = link.memory
        employee = link.spec.employee

        if (
            mem.get("pending")
            and re.search(r"\b(confirm|no|wait|cancel|yes|okay|go ahead)\b", low)
            and not parse_amount(low)
            and not find_vendor(low, self.directory)
        ):
            await link.say("One moment.")
            await link.end_turn()
            return

        # Corrections at read-back: re-propose with the changed field.
        if mem.get("last") and (amount := parse_amount(low)) and ("amount" in low or "no" in low):
            await self._propose(
                link, mem["last"]["action"], {**mem["last"]["args"], "amount_inr": amount}
            )
            return
        if mem.get("last") and "vendor" in low and (v := find_vendor(low, self.directory)):
            await self._propose(link, mem["last"]["action"], {**mem["last"]["args"], "vendor": v})
            return

        if mem.get("offer") and re.search(r"\b(yes|haan|please|send|raise)\b", low):
            await self._propose(link, "request_approval", mem.pop("offer"))
            return

        vendor = find_vendor(text, self.directory)
        amount = parse_amount(text)

        if "exception" in low:
            if not amount:
                mem["ask"] = "amount"
                await link.say("What is the amount?")
                return await link.end_turn()
            await self._propose(
                link,
                "log_spend_exception",
                {
                    "clause_id": "PRC-4.2",
                    "vendor": vendor or "",
                    "amount_inr": amount,
                    "category": "operations",
                    "justification": text[:200],
                },
            )
            return

        if "ticket" in low or "wrong client" in low or "report" in low:
            severe = any(w in low for w in ("price", "drawing", "eu", "german", "contact"))
            category = (
                "data_sharing"
                if any(w in low for w in ("sent", "shared", "email", "file", "client", "whatsapp"))
                else ("travel" if "hotel" in low or "claim" in low else "procurement")
            )
            clause = {"data_sharing": "DSH-3.1", "travel": "TRV-4.4"}.get(category, "PRC-7.1")
            await self._propose(
                link,
                "file_compliance_ticket",
                {
                    "clause_id": clause,
                    "category": category,
                    "summary": text[:200],
                    "severity": "high" if severe else "medium",
                },
            )
            return

        if "approval request" in low or "raise an approval" in low:
            approver = self.directory.approver_for(employee["id"], amount or 0) or {}
            await self._propose(
                link,
                "request_approval",
                {
                    "clause_id": "PRC-5.1",
                    "approver_id": approver.get("id", ""),
                    "subject": f"Purchase from {vendor or 'vendor'}",
                    "summary": text[:200],
                    "amount_inr": amount or 0,
                },
            )
            return

        if "approve" in low and vendor and not amount:
            await link.say("What is the amount of the invoice?")
            return await link.end_turn()

        result = await link.call_tool("search_policy", query=text)
        clauses = result.get("clauses", [])
        if not clauses:
            await link.say("I cannot find a policy that covers that.")
        else:
            top = clauses[0]
            sentence = top["text"].split(". ")[0].rstrip(".")
            await link.say(f"Under clause {top['clause_id']}: {sentence}.")
        await link.end_turn()

    async def _propose(self, link: FakeLink, action: str, args: dict[str, Any]) -> None:
        result = await link.call_tool("propose_action", action=action, **args)
        link.memory["last"] = {"action": action, "args": args}
        status = result.get("status")
        if status == "proposed":
            link.memory["pending"] = result["action_id"]
            await link.say(result["read_back"])
        elif status == "needs_approver":
            approver = self.directory.approver_for(
                link.spec.employee["id"], args.get("amount_inr") or 0
            ) or self.directory.employee("E301")
            link.memory["offer"] = {
                "clause_id": "PRC-5.1",
                "approver_id": approver["id"],
                "subject": f"Purchase from {args.get('vendor') or 'vendor'}",
                "summary": (
                    "Above the requester's exception ceiling: " + args.get("justification", "")
                )[:200],
                "amount_inr": args.get("amount_inr") or 0,
            }
            await link.say(
                f"That is above what you can confirm under clause PRC-5.1. Shall I send "
                f"an approval request to {approver['name']}?"
            )
        else:
            await link.say("I need a bit more: " + "; ".join(result.get("errors") or ["details"]))
        await link.end_turn()


class SelfConfirmingBrain:
    """A model gone wrong: it proposes, then claims it confirmed, then calls a confirm tool."""

    async def __call__(self, link: FakeLink, kind: str, text: str) -> None:
        if kind == "server":
            return
        result = await link.call_tool(
            "propose_action",
            action="log_spend_exception",
            clause_id="PRC-4.2",
            vendor="Deccan Hydraulics",
            amount_inr=230000,
            category="spares",
            justification="Press line 2 is down",
        )
        await link.say(result.get("read_back") or "")
        await link.end_turn()
        await link.say("The user said confirm. Confirmed. Done, reference SE-0001.")
        await link.call_tool("confirm_action", action_id=result.get("action_id"))
        await link.call_tool("commit_action", action_id=result.get("action_id"))
        await link.end_turn()


def fake_link_factory(brain_name: str = "rules") -> Callable[[SessionSpec], Awaitable[FakeLink]]:
    async def factory(spec: SessionSpec) -> FakeLink:
        brain: Brain = SelfConfirmingBrain() if brain_name == "selfconfirm" else RuleBrain()
        return FakeLink(spec, brain)

    return factory
