"""Who may start a voice session, and how many a day.

Two codes: one for the judges, one for everyone else (guests). Each has its own daily cap, so
guests can never use up the judges' sessions. The counts are in Firestore, one document per day
and group, so they survive a restart and are shared by every Cloud Run instance. If the count
cannot be read or written, no session starts: the spend cap behind this demo matters more than
one more visitor.
"""

from __future__ import annotations

import hmac
import logging
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal

from app.config import Settings
from app.policy.directory import IST

log = logging.getLogger(__name__)

Tier = Literal["judge", "guest"]
COLLECTION = "askfirst_daily_use"


@dataclass(frozen=True)
class Plan:
    tier: Tier
    sessions_per_day: int
    sessions_per_hour: int
    session_seconds: int


class QuotaUnavailable(Exception):
    """The daily count could not be read or written."""


def plans(settings: Settings) -> dict[Tier, Plan]:
    return {
        "judge": Plan(
            "judge",
            settings.judge_sessions_per_day,
            settings.max_sessions_per_hour,
            settings.session_time_limit_seconds,
        ),
        "guest": Plan(
            "guest",
            settings.guest_sessions_per_day,
            settings.guest_sessions_per_hour,
            settings.guest_session_limit_seconds,
        ),
    }


def tier_of(code: str | None, settings: Settings) -> Tier | None:
    """Which code this is. Both are always compared, so timing gives nothing away. Without a judge
    code (local runs) everyone is let in; a guest code alone never opens the demo."""
    given = (code or "").strip().encode()
    judge, guest = settings.demo_access_code.encode(), settings.guest_access_code.encode()
    is_judge = hmac.compare_digest(given, judge)
    is_guest = hmac.compare_digest(given, guest)
    if not judge:
        return "judge"
    if is_judge:
        return "judge"
    return "guest" if guest and is_guest else None


class DailyUse:
    """Counts per group and day (India time), in the same document database as the registers."""

    def __init__(self, db: Any, clock: Callable[[], float] = time.time) -> None:
        self.db, self.clock = db, clock

    def day(self) -> str:
        return datetime.fromtimestamp(self.clock(), IST).strftime("%Y-%m-%d")

    def take(self, what: str, cap: int) -> bool:
        """Use one of today's `cap`. False when they are gone. Read and write are one transaction,
        so two instances can never hand out the same last one."""
        key = f"{self.day()}_{what}"

        def txn(t) -> bool:
            used = int((t.get(COLLECTION, key) or {}).get("used", 0))
            if used >= cap:
                return False
            t.set(COLLECTION, key, {"used": used + 1, "day": self.day(), "what": what})
            return True

        try:
            return self.db.transaction(txn)
        except Exception as exc:
            log.exception("daily use could not be counted; refusing")
            raise QuotaUnavailable(str(exc)) from exc


class HourlyUse:
    """A short-term brake per group, in this instance's memory."""

    def __init__(self, clock: Callable[[], float] = time.time) -> None:
        self.clock = clock
        self._starts: dict[str, deque[float]] = {}

    def take(self, tier: str, cap: int) -> bool:
        starts, now = self._starts.setdefault(tier, deque()), self.clock()
        while starts and now - starts[0] > 3600:
            starts.popleft()
        if len(starts) >= cap:
            return False
        starts.append(now)
        return True


def refusal(reason: str, plan: Plan) -> str:
    """What the page says. Plain, with no blame; the page adds a link to the video."""
    if reason == "day":
        who = "judges'" if plan.tier == "judge" else "guest"
        return (
            f"Today's {who} sessions are all used ({plan.sessions_per_day} a day). "
            "New ones start at midnight, India time."
        )
    if reason == "hour":
        return "The demo is busy right now. Please try again in a few minutes."
    return "The demo cannot check today's limit right now, so it is not starting new sessions."
