"""The boundary between AskFirst and a live speech model.

A ModelLink turns a model session into a small set of events. The ADK link (adk_link.py) talks to
Gemini Live on Vertex AI; the fake links (fake.py) script a model for tests and offline demos.
The session code (session.py) only ever sees these events, so it is tested without any model.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, Protocol


@dataclass(frozen=True)
class UserTranscript:
    """Input transcription of the user's own audio. The only text the gate may act on."""

    text: str
    finished: bool = False


@dataclass(frozen=True)
class AgentTranscript:
    """Transcription of what the model says. Logged; never acted on."""

    text: str
    finished: bool = False


@dataclass(frozen=True)
class AgentAudio:
    data: bytes  # 16-bit PCM, 24 kHz, mono


@dataclass(frozen=True)
class TurnComplete:
    idle: bool = True  # False when the model says more turns will follow


@dataclass(frozen=True)
class Interrupted:
    pass


@dataclass(frozen=True)
class LinkError:
    message: str
    fatal: bool = False


@dataclass(frozen=True)
class Usage:
    """Token usage reported by the model (raw, as sent), for measured cost per conversation."""

    data: dict


LinkEvent = (
    UserTranscript | AgentTranscript | AgentAudio | TurnComplete | Interrupted | LinkError | Usage
)


@dataclass
class SessionSpec:
    session_id: str
    employee: dict[str, Any]
    system_prompt: str
    tools: dict[str, Callable[..., Any]] = field(default_factory=dict)
    vocabulary: list[str] = field(default_factory=list)
    own_turns: bool = False  # our server marks where the user's turns start and end


class ModelLink(Protocol):
    async def send_audio(self, pcm16k: bytes) -> None: ...
    async def send_text(self, text: str) -> None: ...
    async def mark_turn(self, started: bool) -> None: ...  # only with own_turns
    def events(self) -> AsyncIterator[LinkEvent]: ...
    async def close(self) -> None: ...


LinkFactory = Callable[[SessionSpec], Awaitable[ModelLink]]
