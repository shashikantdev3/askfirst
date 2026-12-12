"""HTTP and WebSocket hardening for the public demo. See SECURITY.md for the threat model."""

from __future__ import annotations

import hmac
import os
import secrets
import time
from collections import deque
from urllib.parse import urlsplit

CSP = "; ".join(
    [
        "default-src 'none'",
        "script-src 'self'",
        "worker-src 'self'",
        "style-src 'self'",
        "img-src 'self' data:",
        "connect-src 'self'",
        "base-uri 'none'",
        "form-action 'self'",
        "frame-ancestors 'none'",  # the confirm page must never sit inside someone else's page
    ]
)

SECURITY_HEADERS = {
    "Content-Security-Policy": CSP,
    "X-Frame-Options": "DENY",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Permissions-Policy": "microphone=(self), camera=(), geolocation=()",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Strict-Transport-Security": "max-age=31536000",
    # Revalidate pages and scripts every time, so a redeploy never leaves a stale client.
    "Cache-Control": "no-cache",
}

MAX_START_BYTES = 2_048
MAX_TEXT_BYTES = 4_096
MAX_AUDIO_BYTES = 32_000  # one second of 16 kHz 16-bit mono; the page sends 40 ms at a time


def client_address(headers, peer: str | None) -> str:
    """The caller's address. On Cloud Run the last X-Forwarded-For entry is the one Google's front
    end added; anything before it is whatever the caller typed."""
    if os.environ.get("K_SERVICE"):
        forwarded = headers.get("x-forwarded-for", "")
        if forwarded:
            return forwarded.split(",")[-1].strip()
    return peer or "unknown"


def same_origin(headers) -> bool:
    """A browser always sends Origin on a WebSocket. Another site's page is refused; tools without
    an Origin still need the access code."""
    origin = headers.get("origin")
    return not origin or urlsplit(origin).netloc.lower() == headers.get("host", "").lower()


class WrongCodeLimit:
    """After `limit` wrong codes in `window` seconds a client has to wait. Phones on one mobile
    network can share an address, so the limit is well above what one person mistypes."""

    def __init__(self, limit: int = 30, window: float = 600.0, clock=time.monotonic) -> None:
        self.limit, self.window, self.clock = limit, window, clock
        self._misses: dict[str, deque[float]] = {}

    def blocked(self, client: str) -> bool:
        misses = self._misses.get(client)
        if not misses:
            return False
        while misses and self.clock() - misses[0] > self.window:
            misses.popleft()
        if not misses:
            del self._misses[client]
        return len(misses) >= self.limit

    def miss(self, client: str) -> None:
        if len(self._misses) > 10_000:
            self._misses.clear()  # bounded memory matters more than remembering every miss
        self._misses.setdefault(client, deque(maxlen=self.limit)).append(self.clock())


class ApproverTokens:
    """Demo approver sign-in: a signed token for one approver, in one workspace, for some hours.

    The key is ASKFIRST_APPROVER_SECRET (deploy.ps1 makes a random one, so both instances agree)
    or, without it, random bytes made when the process starts. It is never derived from anything
    public.
    """

    def __init__(self, ttl_seconds: int = 8 * 3600, clock=time.time) -> None:
        self.ttl, self.clock = ttl_seconds, clock
        secret = os.environ.get("ASKFIRST_APPROVER_SECRET", "")
        self._key = secret.encode() if len(secret) >= 32 else secrets.token_bytes(32)

    def _sign(self, approver_id: str, workspace: str, expires: str) -> str:
        message = f"{approver_id}|{workspace}|{expires}".encode()
        return hmac.new(self._key, message, "sha256").hexdigest()

    def issue(self, approver_id: str, workspace: str) -> str:
        expires = str(int(self.clock()) + self.ttl)
        return f"{approver_id}.{expires}.{self._sign(approver_id, workspace, expires)}"

    def approver(self, token: str | None, workspace: str) -> str | None:
        parts = (token or "").split(".")
        if len(parts) != 3 or not parts[1].isdigit():
            return None
        approver_id, expires, sig = parts
        if not hmac.compare_digest(self._sign(approver_id, workspace, expires), sig):
            return None
        return approver_id if int(expires) > self.clock() else None
