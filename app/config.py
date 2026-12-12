"""Settings. Model names and regions live in askfirst.toml, never in code.

Order of precedence: environment variable > askfirst.local.toml (git-ignored) > askfirst.toml.
No secrets are read here: Vertex AI uses Application Default Credentials.
"""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _load_toml() -> dict:
    data: dict = {}
    for name in ("askfirst.toml", "askfirst.local.toml"):
        path = ROOT / name
        if path.exists():
            with path.open("rb") as f:
                for section, values in tomllib.load(f).items():
                    data.setdefault(section, {}).update(values)
    return data


@dataclass(frozen=True)
class Settings:
    project: str = ""
    live_location: str = "us-central1"
    live_model: str = ""
    text_location: str = "global"
    text_model: str = ""
    embedding_location: str = "us-central1"
    embedding_model: str = ""
    voice_name: str = ""
    language_code: str = "en-IN"
    thinking_budget: int = -1  # -1: model default; 0: no thinking (lower latency)
    policies_in_prompt: int = 1  # 1: all clauses in the voice instruction (no tool hop needed)
    store: str = "memory"  # "memory" or "firestore"
    audit: str = "memory"  # "memory" or "bigquery"
    bigquery_dataset: str = "askfirst"
    pending_ttl_seconds: float = 60.0
    noise_gate: int = 1  # 1: in a noisy place, our server hears the user's turns (noise_gate.py)
    voice_number: str = "noisy"  # number on the screen: "noisy", "always" or "off"
    demo_access_code: str = ""  # the judges' code
    guest_access_code: str = ""  # optional, for everyone else; empty: no guests
    session_time_limit_seconds: int = 600
    guest_session_limit_seconds: int = 240
    judge_sessions_per_day: int = 25
    guest_sessions_per_day: int = 8
    guest_sessions_per_hour: int = 5
    video_url: str = ""  # shown when the demo cannot start a session
    max_sessions_per_hour: int = 30
    extra: dict = field(default_factory=dict)


_ENV = {
    "project": "ASKFIRST_PROJECT",
    "live_location": "ASKFIRST_LIVE_LOCATION",
    "live_model": "ASKFIRST_LIVE_MODEL",
    "text_location": "ASKFIRST_TEXT_LOCATION",
    "text_model": "ASKFIRST_TEXT_MODEL",
    "embedding_location": "ASKFIRST_EMBEDDING_LOCATION",
    "embedding_model": "ASKFIRST_EMBEDDING_MODEL",
    "voice_name": "ASKFIRST_VOICE",
    "language_code": "ASKFIRST_LANGUAGE",
    "thinking_budget": "ASKFIRST_THINKING_BUDGET",
    "policies_in_prompt": "ASKFIRST_POLICIES_IN_PROMPT",
    "store": "ASKFIRST_STORE",
    "audit": "ASKFIRST_AUDIT",
    "bigquery_dataset": "ASKFIRST_BQ_DATASET",
    "pending_ttl_seconds": "ASKFIRST_PENDING_TTL",
    "noise_gate": "ASKFIRST_NOISE_GATE",
    "voice_number": "ASKFIRST_VOICE_NUMBER",
    "demo_access_code": "ASKFIRST_DEMO_CODE",
    "guest_access_code": "ASKFIRST_GUEST_CODE",
    "session_time_limit_seconds": "ASKFIRST_SESSION_LIMIT",
    "guest_session_limit_seconds": "ASKFIRST_GUEST_SESSION_LIMIT",
    "judge_sessions_per_day": "ASKFIRST_JUDGE_SESSIONS_PER_DAY",
    "guest_sessions_per_day": "ASKFIRST_GUEST_SESSIONS_PER_DAY",
    "guest_sessions_per_hour": "ASKFIRST_GUEST_SESSIONS_PER_HOUR",
    "video_url": "ASKFIRST_VIDEO_URL",
    "max_sessions_per_hour": "ASKFIRST_MAX_SESSIONS_PER_HOUR",
}


def load_settings() -> Settings:
    toml = _load_toml()
    flat: dict = {}
    for section in ("models", "app", "demo"):
        flat.update(toml.get(section, {}))
    defaults = Settings()
    values: dict = {}
    for name, env in _ENV.items():
        raw = os.environ.get(env, flat.get(name, getattr(defaults, name)))
        kind = type(getattr(defaults, name))
        values[name] = kind(raw) if raw is not None else raw
    if not values["project"]:
        values["project"] = os.environ.get("GOOGLE_CLOUD_PROJECT", "")
    return Settings(**values)
