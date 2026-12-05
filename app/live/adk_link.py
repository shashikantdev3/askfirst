"""ModelLink over Google ADK bidi-streaming with Gemini Live on Vertex AI.

Written against google-adk 2.16 and google-genai 3.7 (checked 2026-12-05). Uses Application
Default Credentials; no API keys. Only `event.input_transcription` is mapped to UserTranscript:
events with author "user" that carry content (for example our own injected text) are not.
"""

from __future__ import annotations

import logging
import os
from collections.abc import AsyncIterator

from app.config import Settings
from app.live.link import (
    AgentAudio,
    AgentTranscript,
    Interrupted,
    LinkError,
    LinkEvent,
    SessionSpec,
    TurnComplete,
    Usage,
    UserTranscript,
)

log = logging.getLogger(__name__)
APP_NAME = "askfirst"


def configure_vertex_env(settings: Settings) -> None:
    os.environ.setdefault("GOOGLE_GENAI_USE_ENTERPRISE", "TRUE")
    os.environ.setdefault("GOOGLE_GENAI_USE_VERTEXAI", "TRUE")
    if settings.project:
        os.environ.setdefault("GOOGLE_CLOUD_PROJECT", settings.project)
    os.environ["GOOGLE_CLOUD_LOCATION"] = settings.live_location


class AdkLink:
    def __init__(self, settings: Settings, spec: SessionSpec) -> None:
        from google.adk.agents import LlmAgent
        from google.adk.agents.live_request_queue import LiveRequestQueue
        from google.adk.agents.run_config import RunConfig, StreamingMode
        from google.adk.runners import Runner
        from google.adk.sessions import InMemorySessionService
        from google.genai import types

        configure_vertex_env(settings)
        self.types = types
        self.spec = spec
        gen_config = None
        if settings.thinking_budget >= 0:
            gen_config = types.GenerateContentConfig(
                thinking_config=types.ThinkingConfig(thinking_budget=settings.thinking_budget)
            )
        agent = LlmAgent(
            name="askfirst",
            model=settings.live_model,
            instruction=spec.system_prompt,
            tools=list(spec.tools.values()),
            generate_content_config=gen_config,
        )
        self.runner = Runner(
            app_name=APP_NAME,
            agent=agent,
            session_service=InMemorySessionService(),
            auto_create_session=True,
        )
        self.queue = LiveRequestQueue()
        speech = types.SpeechConfig(language_code=settings.language_code)
        if settings.voice_name:
            speech.voice_config = types.VoiceConfig(
                prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name=settings.voice_name)
            )
        # Bias recognition toward names and units. "confirm" is deliberately NOT in this list:
        # biasing towards it would make noise more likely to be heard as a confirmation.
        input_tx = types.AudioTranscriptionConfig(
            custom_vocabulary=[v for v in spec.vocabulary if "confirm" not in v.lower()][:100]
            or None,
        )
        self.run_config = RunConfig(
            streaming_mode=StreamingMode.BIDI,
            response_modalities=[types.Modality.AUDIO],
            speech_config=speech,
            input_audio_transcription=input_tx,
            output_audio_transcription=types.AudioTranscriptionConfig(),
            session_resumption=types.SessionResumptionConfig(),
            context_window_compression=types.ContextWindowCompressionConfig(
                trigger_tokens=100_000,
                sliding_window=types.SlidingWindow(target_tokens=60_000),
            ),
        )

    async def send_audio(self, pcm16k: bytes) -> None:
        self.queue.send_realtime(self.types.Blob(data=pcm16k, mime_type="audio/pcm;rate=16000"))

    async def send_text(self, text: str) -> None:
        self.queue.send_content(
            self.types.Content(role="user", parts=[self.types.Part.from_text(text=text)])
        )

    async def close(self) -> None:
        self.queue.close()

    async def events(self) -> AsyncIterator[LinkEvent]:
        types = self.types
        try:
            async for ev in self.runner.run_live(
                user_id=self.spec.employee["id"],
                session_id=self.spec.session_id,
                live_request_queue=self.queue,
                run_config=self.run_config,
            ):
                if ev.input_transcription is not None and ev.input_transcription.text is not None:
                    yield UserTranscript(
                        ev.input_transcription.text, bool(ev.input_transcription.finished)
                    )
                if ev.output_transcription is not None:
                    yield AgentTranscript(
                        ev.output_transcription.text or "", bool(ev.output_transcription.finished)
                    )
                if ev.author != "user" and ev.content and ev.content.parts:
                    for part in ev.content.parts:
                        blob = part.inline_data
                        if blob and blob.data and (blob.mime_type or "").startswith("audio/"):
                            yield AgentAudio(blob.data)
                if ev.interrupted:
                    yield Interrupted()
                if ev.turn_complete:
                    status = getattr(ev, "interaction_status", None)
                    yield TurnComplete(idle=status in (None, types.InteractionStatus.IDLE))
                if getattr(ev, "usage_metadata", None):
                    yield Usage(ev.usage_metadata.model_dump(mode="json", exclude_none=True))
                if getattr(ev, "error_code", None):
                    yield LinkError(f"{ev.error_code}: {ev.error_message}", fatal=False)
        except Exception as exc:  # surfaced to the page; the gate state is unaffected
            log.exception("live session failed")
            yield LinkError(f"live session failed: {type(exc).__name__}", fatal=True)


def adk_link_factory(settings: Settings):
    async def factory(spec: SessionSpec) -> AdkLink:
        return AdkLink(settings, spec)

    return factory
