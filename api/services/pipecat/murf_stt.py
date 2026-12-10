"""Murf real-time speech-to-text (Finch-Indic, https://murf.ai/api/docs/speech-to-text).

Audio goes as binary frames after one ``AudioConfig`` message that names its
codec and rate; control messages are JSON text. Murf answers with ``partial``
messages, each carrying the whole turn so far, and one ``final`` per turn.

Turns are ours. The session runs with ``commit_mode=manual``, so a pause never
ends a turn on Murf's side: when the local VAD hears the caller stop we send
``Finalize`` and Murf returns that turn's transcript at once. While no audio
flows (e.g. the input is muted while the bot speaks) a ``KeepAlive`` stops
Murf closing the idle session.

Murf reports every fatal error as an ``Error`` message followed by a close
code. A rejected or revoked key (4001, 4006) and missing credit (4003, 4005)
are reported with an HTTP-style status so the campaign breaker can pause, and
end reconnecting; a rejected setting (4002) also ends it. The rest (concurrency
limit, idle timeout, Murf-side faults) reconnect with backoff.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any, AsyncGenerator, Iterable, Optional
from urllib.parse import urlencode

from loguru import logger

from pipecat.audio.utils import create_stream_resampler
from pipecat.frames.frames import (
    ErrorFrame,
    Frame,
    InterimTranscriptionFrame,
    TranscriptionFrame,
    VADUserStartedSpeakingFrame,
    VADUserStoppedSpeakingFrame,
)
from pipecat.processors.frame_processor import FrameDirection
from pipecat.services.settings import STTSettings
from pipecat.services.stt_service import WebsocketSTTService
from pipecat.transcriptions.language import Language
from pipecat.utils.time import time_now_iso8601

from api.services.pipecat.provider_rejection import (
    PROVIDER_PAUSE_STATUSES,
    ProviderRejectionAwareWebsocket,
    provider_http_status,
)

try:
    from websockets.asyncio.client import connect as websocket_connect
    from websockets.protocol import State
except ModuleNotFoundError as e:
    logger.error(f"Exception: {e}")
    raise Exception(f"Missing module: {e}") from e

MURF_STT_URL = "wss://in.api.murf.ai/v1/transcription/stream-input"
MURF_STT_MODEL = "finch_indic_1.0"
MURF_MAX_KEYWORDS = 100
# Murf only ends a turn when asked (``Finalize``), and we ask when the local VAD
# hears the caller stop. A short word can slip past that (the VAD stops before
# Murf has registered the speech, or never hears it), leaving text no one will
# commit. Once the text has held still this long with no speech under way, we
# ask ourselves.
MURF_IDLE_FINALIZE_SECS = 0.8
# Rates Murf accepts for every codec; anything else is resampled to 16 kHz.
MURF_SAMPLE_RATES = (8000, 12000, 16000, 24000, 32000, 44100, 48000)

# Close codes Murf documents for streaming STT, read as HTTP-style statuses.
_CLOSE_STATUS = {
    4001: 401,  # invalid or missing key
    4006: 401,  # key revoked mid-session
    4003: 402,  # not enough credit to start
    4005: 402,  # credit ran out mid-session
}
_CLOSE_BAD_SETTINGS = 4002  # a setting or the audio was refused; a retry is refused too


class MurfSTTError(Exception):
    """A Murf refusal or failure, with an HTTP-style status when one applies."""

    def __init__(self, message: str, status_code: Optional[int] = None):
        super().__init__(message)
        self.status_code = status_code


def clean_keywords(terms: Optional[Iterable[str]]) -> list[str]:
    """The agent's dictionary words: trimmed, unique, without commas, at most 100.

    Murf takes keywords as one comma-separated value, so a comma inside a
    word would split it.
    """
    cleaned: list[str] = []
    for term in terms or []:
        term = " ".join((term or "").replace(",", " ").split())
        if term and term not in cleaned:
            cleaned.append(term)
    if len(cleaned) > MURF_MAX_KEYWORDS:
        logger.warning(
            f"Murf STT: using the first {MURF_MAX_KEYWORDS} of {len(cleaned)} dictionary words."
        )
        cleaned = cleaned[:MURF_MAX_KEYWORDS]
    return cleaned


def _language(code: Any) -> Optional[Language]:
    try:
        return Language(str(code).replace("_", "-")) if code else None
    except ValueError:
        try:
            return Language(str(code).split("_")[0].split("-")[0].lower())
        except ValueError:
            return None


class MurfSTTService(ProviderRejectionAwareWebsocket, WebsocketSTTService):
    """Murf streaming transcription, with turns ended by the local VAD."""

    def __init__(
        self,
        *,
        api_key: str,
        model: str = MURF_STT_MODEL,
        languages: Optional[Iterable[str]] = ("hi", "en_IN"),
        keywords: Optional[Iterable[str]] = None,
        keyword_boost: float = 0.5,
        script: str = "mixed",
        text_formatting: bool = True,
        background_voice_cancellation: bool = False,
        url: str = MURF_STT_URL,
        **kwargs,
    ):
        """Initialize the service.

        Args:
            api_key: Murf API key, sent in the ``api-key`` handshake header.
            model: Murf STT model.
            languages: Language values callers speak (e.g. ``hi``, ``en_IN``);
                empty detects any of the model's languages.
            keywords: Words likely to be said (the agent's dictionary), boosted
                in recognition.
            keyword_boost: How strongly the keywords are favoured, 0 to 1.
            script: ``mixed`` (Murf's default), ``native`` or ``romanized``.
            text_formatting: Write numbers and similar terms as digits.
            background_voice_cancellation: Ignore voices near the caller.
            url: Streaming endpoint.
            **kwargs: Passed to the parent service.
        """
        if not api_key or not str(api_key).strip():
            raise ValueError("Murf API key is required and cannot be empty")
        kwargs.setdefault("ttfs_p99_latency", 1.0)
        # Murf closes a session that gets neither audio nor a KeepAlive.
        kwargs.setdefault("keepalive_timeout", 2.0)
        kwargs.setdefault("keepalive_interval", 1.0)
        super().__init__(settings=STTSettings(model=model, language=None), **kwargs)
        self._api_key = str(api_key).strip()
        self._model = model
        self._url = url
        self._languages = list(languages or [])
        self._keywords = clean_keywords(keywords)
        self._keyword_boost = keyword_boost
        self._script = script
        self._text_formatting = text_formatting
        self._background_voice_cancellation = background_voice_cancellation

        self._receive_task = None
        # Safety net for text Murf holds but our VAD never asked it to commit.
        self._vad_speaking = False
        self._partial_text = ""
        self._idle_finalize_task = None
        self._rejected_status: Optional[int] = None
        # Set once Murf refuses the key, credit or a setting; reconnecting stops.
        self._refused = False
        self._error_message: Optional[str] = None
        self._audio_rate: Optional[int] = None
        self._resampler = create_stream_resampler()

    def can_generate_metrics(self) -> bool:
        return True

    def _redact(self, text: Any) -> str:
        """Never let the key reach a log or an error."""
        text = str(text)
        return text.replace(self._api_key, "***") if self._api_key else text

    def _connect_url(self) -> str:
        params: dict[str, Any] = {"model": self._model, "commit_mode": "manual"}
        if self._languages:
            params["language"] = ",".join(self._languages)
        if self._keywords:
            params["keywords"] = ",".join(self._keywords)
            params["alpha"] = self._keyword_boost
        if self._script in ("native", "romanized"):
            params["mode"] = self._script
        if self._text_formatting:
            params["text_formatting"] = "true"
        if self._background_voice_cancellation:
            params["bvc"] = "true"
        return f"{self._url}?{urlencode(params)}"

    def _audio_config(self) -> dict[str, Any]:
        rate = self.sample_rate if self.sample_rate in MURF_SAMPLE_RATES else 16000
        self._audio_rate = rate
        return {"type": "AudioConfig", "codec": "pcm_s16le", "sample_rate": rate, "channels": 1}

    # ── Connection ───────────────────────────────────────────────────

    async def start(self, frame):
        await super().start(frame)
        await self._connect()

    async def _connect(self):
        await self._connect_websocket()
        await super()._connect()
        # The receive loop starts even if this first connect failed (a blip at
        # call start): it finds no socket and reconnects with backoff.
        if not self._receive_task:
            self._receive_task = self.create_task(self._receive_task_handler(self._report_error))

    async def _disconnect(self):
        await super()._disconnect()
        await self._cancel_idle_finalize()
        if self._receive_task:
            await self.cancel_task(self._receive_task)
            self._receive_task = None
        await self._disconnect_websocket()

    async def _connect_websocket(self):
        if self._websocket and self._websocket.state is State.OPEN:
            return
        self._error_message = None
        try:
            self._websocket = await websocket_connect(
                self._connect_url(),
                additional_headers={"api-key": self._api_key},
                max_size=None,
            )
            # Must be the first text message, before any audio.
            await self._websocket.send(json.dumps(self._audio_config()))
            await self._call_event_handler("on_connected")
        except Exception as e:
            websocket, self._websocket = self._websocket, None
            if websocket is not None:
                try:
                    await websocket.close()
                except Exception:
                    pass
            # Murf can refuse the session while the AudioConfig is still going out.
            refusal = self._refusal(e)
            if refusal is not None:
                message, status = refusal
            else:
                message = self._redact(f"Unable to connect to Murf STT: {e}")
                status = provider_http_status(e, message)
                if status in PROVIDER_PAUSE_STATUSES:
                    # Another connection would be refused the same way.
                    self._rejected_status = status
                    self._refused = True
            await self.push_error(error_msg=message, exception=MurfSTTError(message, status))
            await self._call_event_handler("on_connection_error", message)

    async def _disconnect_websocket(self):
        websocket, self._websocket = self._websocket, None
        try:
            if websocket is not None and websocket.state is State.OPEN:
                try:
                    # Murf sends the open turn's final, then closes.
                    await websocket.send(json.dumps({"type": "CloseStream"}))
                except Exception:
                    pass
                await websocket.close()
        except Exception as e:
            logger.warning(f"{self} error closing websocket: {self._redact(e)}")
        finally:
            await self._call_event_handler("on_disconnected")

    def _get_websocket(self):
        if self._websocket:
            return self._websocket
        raise Exception("Websocket not connected")

    def _refusal(self, error) -> Optional[tuple[str, Optional[int]]]:
        """Read a close that no reconnect can fix, and stop reconnecting.

        Returns the message to report and its HTTP-style status (``None`` for a
        refused setting, which is not the account's fault and does not pause a
        campaign), or ``None`` when the close is worth retrying.
        """
        code = getattr(getattr(error, "rcvd", None), "code", None)
        if code not in _CLOSE_STATUS and code != _CLOSE_BAD_SETTINGS:
            return None
        status = _CLOSE_STATUS.get(code)
        reason = self._error_message or getattr(error.rcvd, "reason", "") or "no reason"
        prefix = f"Murf STT error (status {status})" if status else "Murf STT refused the session"
        self._refused = True
        if status is not None:
            self._rejected_status = status
        return self._redact(f"{prefix}: {reason} (close {code})"), status

    async def _maybe_try_reconnect(self, error_message, report_error, error=None):
        if self._refused:
            return False
        refusal = self._refusal(error)
        if refusal is not None:
            message, status = refusal
            await report_error(ErrorFrame(error=message, exception=MurfSTTError(message, status)))
            return False
        return await super()._maybe_try_reconnect(error_message, report_error, error)

    def _is_keepalive_ready(self) -> bool:
        return self._websocket is not None and self._websocket.state is State.OPEN

    async def _send_keepalive(self, silence: bytes):
        if self._is_keepalive_ready():
            await self._websocket.send(json.dumps({"type": "KeepAlive"}))

    # ── Audio in ─────────────────────────────────────────────────────

    async def run_stt(self, audio: bytes) -> AsyncGenerator[Frame | None, None]:
        websocket = self._websocket
        if websocket is not None and websocket.state is State.OPEN:
            try:
                if self._audio_rate and self._audio_rate != self.sample_rate:
                    audio = await self._resample(audio)
                await websocket.send(audio)
            except Exception as e:
                # The receive loop sees the dead socket and reconnects.
                logger.debug(f"{self} could not send audio: {self._redact(e)}")
        yield None

    async def _resample(self, audio: bytes) -> bytes:
        return await self._resampler.resample(audio, self.sample_rate, self._audio_rate)

    async def process_frame(self, frame: Frame, direction: FrameDirection):
        await super().process_frame(frame, direction)
        if isinstance(frame, VADUserStartedSpeakingFrame):
            self._vad_speaking = True
            await self._cancel_idle_finalize()
        elif isinstance(frame, VADUserStoppedSpeakingFrame):
            self._vad_speaking = False
            await self._cancel_idle_finalize()
            await self._finalize_turn()

    async def _finalize_turn(self):
        """Ask Murf for the open turn's transcript now."""
        websocket = self._websocket
        if websocket is None or websocket.state is not State.OPEN:
            return
        try:
            await websocket.send(json.dumps({"type": "Finalize"}))
            self.request_finalize()
        except Exception as e:
            logger.debug(f"{self} could not finalize the turn: {self._redact(e)}")

    # ── Idle commit ──────────────────────────────────────────────────

    async def _cancel_idle_finalize(self):
        task, self._idle_finalize_task = self._idle_finalize_task, None
        if task is not None:
            await self.cancel_task(task)

    async def _arm_idle_finalize(self):
        """Restart the wait after Murf's text last changed."""
        await self._cancel_idle_finalize()
        self._idle_finalize_task = self.create_task(
            self._idle_finalize(), f"{self}::idle_finalize"
        )

    async def _idle_finalize(self):
        try:
            await asyncio.sleep(MURF_IDLE_FINALIZE_SECS)
        except asyncio.CancelledError:
            return
        self._idle_finalize_task = None
        if self._vad_speaking or not self._partial_text:
            return
        logger.info(
            f"{self} Murf text held for {MURF_IDLE_FINALIZE_SECS}s with no turn end from "
            f"the VAD; committing it ({len(self._partial_text)} chars)"
        )
        await self._finalize_turn()

    # ── Results ──────────────────────────────────────────────────────

    async def _receive_messages(self):
        async for raw in self._get_websocket():
            if not isinstance(raw, str):
                continue
            try:
                event = json.loads(raw)
            except ValueError:
                logger.warning(f"{self} non-JSON message from Murf: {raw[:120]!r}")
                continue
            await self._handle_event(event)

    async def _handle_event(self, event: dict[str, Any]):
        kind = event.get("type")
        if kind == "partial":
            await self._handle_partial(event)
        elif kind == "final":
            await self._handle_final(event)
        elif kind == "SessionStarted":
            logger.info(
                f"{self} Murf session started ({self._model}, "
                f"language={event.get('language') or 'auto'}, "
                f"commit_mode={event.get('commit_mode')}, {len(self._keywords)} keywords)"
            )
        elif kind == "Error":
            # Always followed by the close; the close code decides what happens next.
            self._error_message = self._redact(event.get("message") or "unknown error")
            logger.warning(f"{self} Murf error: {self._error_message}")
        elif kind == "QuotaWarning":
            logger.warning(f"{self} Murf credit is low: {event.get('remaining_funds')} remaining")

    async def _handle_partial(self, event: dict[str, Any]):
        text = (event.get("transcript") or "").strip()
        if not text:
            return
        raw = event.get("rawEvent") or {}
        # Each partial carries the whole turn so far, so an unchanged one means
        # nothing new was heard and the wait must not restart.
        if text != self._partial_text:
            self._partial_text = text
            if not self._vad_speaking:
                await self._arm_idle_finalize()
        await self.push_frame(
            InterimTranscriptionFrame(
                text=text,
                user_id=self._user_id,
                timestamp=time_now_iso8601(),
                language=_language(raw.get("language")),
                result=event,
            )
        )

    async def _handle_final(self, event: dict[str, Any]):
        raw = event.get("rawEvent") or {}
        text = (event.get("transcript") or raw.get("transcript") or "").strip()
        if not text:
            # Murf answers a Finalize that found no speech with an empty final.
            # The speech may still be on its way (it can reach Murf after the
            # request), so the held text and its idle commit stay armed.
            logger.debug(f"{self} Murf sent an empty final (trigger={raw.get('trigger')})")
            return
        # The turn is committed: nothing is left for the idle commit.
        self._partial_text = ""
        await self._cancel_idle_finalize()
        if raw.get("trigger") == "manual":
            # The transcript of the turn our VAD ended: nothing more is coming.
            self.confirm_finalize()
        # Audio seconds since the last final, reported before the transcript so
        # tracing attaches them to the STT span this frame closes.
        await self.emit_stt_usage_metrics()
        await self.push_frame(
            TranscriptionFrame(
                text=text,
                user_id=self._user_id,
                timestamp=time_now_iso8601(),
                language=_language(raw.get("language")),
                result=event,
            )
        )


__all__ = [
    "MURF_STT_MODEL",
    "MURF_STT_URL",
    "MurfSTTService",
    "clean_keywords",
]
