"""Murf speech-to-text: settings, factory, connect URL and the WebSocket protocol."""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock
from urllib.parse import parse_qs, urlparse

import pytest
from pipecat.frames.frames import (
    InputAudioRawFrame,
    InterimTranscriptionFrame,
    TranscriptionFrame,
    VADUserStartedSpeakingFrame,
    VADUserStoppedSpeakingFrame,
)
from pipecat.tests.utils import SleepFrame, run_test
from websockets.asyncio.server import serve

from api.services.configuration.check_validity import UserConfigurationValidator
from api.services.configuration.registry import (
    REGISTRY,
    MurfSTTConfiguration,
    MurfTTSConfiguration,
    ServiceProviders,
    ServiceType,
)
from api.services.pipecat.murf_stt import MurfSTTService, clean_keywords
from api.services.pipecat.service_factory import create_stt_service

# ---------------------------------------------------------------------------
# Settings, factory, key check
# ---------------------------------------------------------------------------


def test_defaults():
    config = MurfSTTConfiguration(api_key="k")
    assert config.provider == ServiceProviders.MURF
    assert config.model == "finch_indic_1.0"
    assert config.languages == ["hi", "en_IN"]
    assert config.script == "mixed"
    assert config.text_formatting is True
    assert config.background_voice_cancellation is False
    assert config.keyword_boost == 0.5


def test_registered_as_a_transcriber_beside_the_voice():
    assert REGISTRY[ServiceType.STT][ServiceProviders.MURF] is MurfSTTConfiguration
    assert REGISTRY[ServiceType.TTS][ServiceProviders.MURF] is MurfTTSConfiguration


def test_languages_are_normalised():
    config = MurfSTTConfiguration(api_key="k", languages=" HI, en ,en-IN, ta")
    assert config.languages == ["hi", "en_IN", "ta"]


def test_an_unsupported_language_is_refused():
    with pytest.raises(ValueError):
        MurfSTTConfiguration(api_key="k", languages=["hi", "ur"])


def test_keyword_boost_is_bounded():
    with pytest.raises(ValueError):
        MurfSTTConfiguration(api_key="k", keyword_boost=1.5)


def test_the_form_offers_the_languages():
    props = MurfSTTConfiguration.model_json_schema()["properties"]
    assert props["languages"]["multi_select"] is True
    assert props["languages"]["default"] == ["hi", "en_IN"]
    assert props["background_voice_cancellation"]["advanced"] is True


def _user_config(**stt):
    base = dict(
        provider=ServiceProviders.MURF.value,
        model="finch_indic_1.0",
        api_key="murf_test_key",
        languages=["hi", "en_IN"],
        script="romanized",
        text_formatting=True,
        background_voice_cancellation=True,
        keyword_boost=0.7,
    )
    base.update(stt)
    return SimpleNamespace(stt=SimpleNamespace(**base))


def test_factory_builds_the_service_with_the_agents_words():
    audio = SimpleNamespace(transport_in_sample_rate=8000, transport_out_sample_rate=8000)
    service = create_stt_service(_user_config(), audio, keyterms=["Think Gas", "Polaris", "Polaris"])
    assert isinstance(service, MurfSTTService)
    assert service._init_sample_rate == 8000
    assert service._languages == ["hi", "en_IN"]
    assert service._keywords == ["Think Gas", "Polaris"]
    assert service._script == "romanized"
    assert service._background_voice_cancellation is True
    assert service._keyword_boost == 0.7


def test_an_empty_key_is_refused():
    with pytest.raises(ValueError):
        MurfSTTService(api_key="  ")


def test_keywords_are_trimmed_unique_comma_free_and_capped():
    assert clean_keywords([" Sahaj  Liberty ", "", "Sahaj Liberty", "A,B"]) == ["Sahaj Liberty", "A B"]
    assert len(clean_keywords([f"w{i}" for i in range(150)])) == 100


def test_the_murf_key_check_covers_transcription():
    assert ServiceProviders.MURF.value in UserConfigurationValidator()._validator_map


# ---------------------------------------------------------------------------
# Connect URL and audio config
# ---------------------------------------------------------------------------


def _query(service):
    return parse_qs(urlparse(service._connect_url()).query)


def test_the_url_asks_for_our_turns_and_the_settings():
    service = MurfSTTService(api_key="k", keywords=["Think Gas", "Polaris"], script="native", sample_rate=8000)
    query = _query(service)
    assert query["model"] == ["finch_indic_1.0"]
    assert query["commit_mode"] == ["manual"]  # our VAD ends turns, not Murf's pauses
    assert query["language"] == ["hi,en_IN"]
    assert query["keywords"] == ["Think Gas,Polaris"]
    assert query["alpha"] == ["0.5"]
    assert query["mode"] == ["native"]
    assert query["text_formatting"] == ["true"]
    assert "bvc" not in query
    assert "api_key" not in query  # the key goes in a header


def test_the_url_without_extras():
    service = MurfSTTService(api_key="k", languages=[], text_formatting=False)
    query = _query(service)
    assert "language" not in query  # auto-detect
    assert "keywords" not in query and "alpha" not in query
    assert "mode" not in query  # mixed is Murf's default
    assert "text_formatting" not in query


@pytest.mark.parametrize("rate, sent", [(8000, 8000), (16000, 16000), (22050, 16000)])
def test_audio_config_uses_a_rate_murf_accepts(rate, sent):
    service = MurfSTTService(api_key="k")
    service._sample_rate = rate
    config = service._audio_config()
    assert config == {"type": "AudioConfig", "codec": "pcm_s16le", "sample_rate": sent, "channels": 1}


# ---------------------------------------------------------------------------
# Results, driven by hand
# ---------------------------------------------------------------------------


def _service(**kwargs):
    service = MurfSTTService(api_key="k", **kwargs)
    service.push_frame = AsyncMock()
    service.push_error = AsyncMock()

    def no_task(coroutine, *args, **kwargs):
        # Driven by hand, without a running pipeline to schedule tasks on.
        coroutine.close()

    service.create_task = no_task
    return service


def _pushed(service, kind):
    return [c.args[0] for c in service.push_frame.call_args_list if isinstance(c.args[0], kind)]


def _partial(text, language="hi"):
    return {"type": "partial", "transcript": text, "rawEvent": {"event": "Update", "language": language}}


def _final(text, trigger="manual", language="hi"):
    return {
        "type": "final",
        "transcript": text,
        "rawEvent": {"event": "EndOfTurn", "trigger": trigger, "language": language, "words": []},
    }


@pytest.mark.asyncio
async def test_partial_and_final_become_frames():
    service = _service()
    await service._handle_event(_partial("mera meter"))
    await service._handle_event(_final("mera meter recharge nahi ho raha"))
    (interim,) = _pushed(service, InterimTranscriptionFrame)
    (final,) = _pushed(service, TranscriptionFrame)
    assert interim.text == "mera meter"
    assert final.text == "mera meter recharge nahi ho raha"
    assert final.language is not None and final.language.value == "hi"


@pytest.mark.asyncio
async def test_english_is_reported_as_english():
    service = _service()
    await service._handle_event(_final("my meter is not working", language="en"))
    (final,) = _pushed(service, TranscriptionFrame)
    assert final.language.value == "en"


@pytest.mark.asyncio
async def test_an_empty_final_is_dropped():
    service = _service()
    await service._handle_event(_final(""))
    assert _pushed(service, TranscriptionFrame) == []


@pytest.mark.asyncio
async def test_an_error_message_is_kept_for_the_close():
    service = _service()
    await service._handle_event({"type": "Error", "message": "insufficient_credits"})
    assert service._error_message == "insufficient_credits"
    service.push_error.assert_not_awaited()  # the close code decides


def _closed(code, reason=""):
    return SimpleNamespace(rcvd=SimpleNamespace(code=code, reason=reason))


@pytest.mark.asyncio
@pytest.mark.parametrize("code, status", [(4001, 401), (4006, 401), (4003, 402), (4005, 402)])
async def test_a_rejected_key_or_credit_is_reported_and_ends_reconnecting(code, status):
    service = _service()
    report = AsyncMock()
    assert await service._maybe_try_reconnect("closed", report, _closed(code, "no")) is False
    assert service._rejected_status == status
    error = report.await_args.args[0]
    assert f"status {status}" in error.error
    # Already rejected: another close never reconnects.
    assert await service._maybe_try_reconnect("closed", AsyncMock()) is False


@pytest.mark.asyncio
async def test_a_refused_setting_ends_reconnecting_without_pausing():
    service = _service()
    report = AsyncMock()
    assert await service._maybe_try_reconnect("closed", report, _closed(4002, "bad mode")) is False
    assert service._rejected_status is None
    assert "bad mode" in report.await_args.args[0].error


# ---------------------------------------------------------------------------
# End to end against a fake Murf server
# ---------------------------------------------------------------------------


class FakeMurf:
    """Speaks Murf's streaming STT protocol, ending a turn on Finalize."""

    def __init__(self, *, reject_key: bool = False):
        self.reject_key = reject_key
        self.path = None
        self.key = None
        self.first_text = None
        self.audio: list[bytes] = []
        self.finalizes = 0
        self.closed_stream = False

    async def handler(self, websocket):
        self.path = websocket.request.path
        self.key = websocket.request.headers.get("api-key")
        if self.reject_key:
            await websocket.send(json.dumps({"type": "Error", "message": "Unauthorized: Invalid or missing API key"}))
            await websocket.close(4001, "Unauthorized")
            return
        await websocket.send(json.dumps({"type": "SessionStarted", "session_id": "s1", "commit_mode": "manual"}))
        async for raw in websocket:
            if isinstance(raw, bytes):
                self.audio.append(raw)
                continue
            message = json.loads(raw)
            if self.first_text is None:
                self.first_text = message
            if message["type"] == "Finalize":
                self.finalizes += 1
                await websocket.send(json.dumps(_partial("haan ji")))
                await websocket.send(json.dumps(_final("haan ji, mera naam Manveer hai")))
            elif message["type"] == "CloseStream":
                self.closed_stream = True
                await websocket.close(1000)
                return


def _audio_frames(count=10):
    # 20 ms of 8 kHz 16-bit silence each, as a phone call delivers it.
    return [InputAudioRawFrame(audio=b"\x00\x00" * 160, sample_rate=8000, num_channels=1) for _ in range(count)]


@pytest.mark.asyncio
async def test_end_to_end_a_turn_is_transcribed():
    fake = FakeMurf()
    async with serve(fake.handler, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        service = MurfSTTService(
            api_key="murf_test_key", keywords=["Manveer"], url=f"ws://127.0.0.1:{port}", sample_rate=8000
        )
        down, _ = await run_test(
            service,
            frames_to_send=[
                SleepFrame(sleep=0.3),
                VADUserStartedSpeakingFrame(),
                *_audio_frames(10),
                VADUserStoppedSpeakingFrame(),
                SleepFrame(sleep=0.5),
            ],
        )

    assert fake.key == "murf_test_key"
    assert "murf_test_key" not in fake.path
    assert "commit_mode=manual" in fake.path and "keywords=Manveer" in fake.path
    assert fake.first_text == {"type": "AudioConfig", "codec": "pcm_s16le", "sample_rate": 8000, "channels": 1}
    assert sum(len(chunk) for chunk in fake.audio) == 10 * 320
    assert fake.finalizes == 1
    assert fake.closed_stream
    finals = [f for f in down if isinstance(f, TranscriptionFrame)]
    assert [f.text for f in finals] == ["haan ji, mera naam Manveer hai"]
    assert finals[0].finalized is True


# ---------------------------------------------------------------------------
# Text Murf holds that the VAD never asked it to commit
# ---------------------------------------------------------------------------


class QuietVadMurf(FakeMurf):
    """Murf hears a word and holds it; the turn only ends on Finalize.

    ``empty_first`` answers the first Finalize with an empty final and sends the
    word only afterwards, the way a short word can reach Murf after the request.
    """

    def __init__(self, *, empty_first: bool = False, speak_on_audio: bool = True):
        super().__init__()
        self.empty_first = empty_first
        self.speak_on_audio = speak_on_audio
        self.spoke = False

    async def handler(self, websocket):
        await websocket.send(json.dumps({"type": "SessionStarted", "session_id": "s1", "commit_mode": "manual"}))
        async for raw in websocket:
            if isinstance(raw, bytes):
                if self.speak_on_audio and not self.spoke and not self.empty_first:
                    self.spoke = True
                    await websocket.send(json.dumps(_partial("हिंदी")))
                continue
            message = json.loads(raw)
            if message["type"] == "Finalize":
                self.finalizes += 1
                if self.empty_first and self.finalizes == 1:
                    await websocket.send(json.dumps(_final("")))
                    self.spoke = True
                    await websocket.send(json.dumps(_partial("हिंदी")))
                elif self.spoke:
                    self.spoke = False
                    await websocket.send(json.dumps(_final("हिंदी")))
                else:
                    await websocket.send(json.dumps(_final("")))
            elif message["type"] == "CloseStream":
                await websocket.close(1000)
                return


async def _run_against(fake, frames, monkeypatch, idle=0.2):
    monkeypatch.setattr("api.services.pipecat.murf_stt.MURF_IDLE_FINALIZE_SECS", idle)
    async with serve(fake.handler, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        service = MurfSTTService(api_key="k", url=f"ws://127.0.0.1:{port}", sample_rate=8000)
        down, _ = await run_test(service, frames_to_send=frames)
    return [f for f in down if isinstance(f, TranscriptionFrame)]


@pytest.mark.asyncio
async def test_text_the_vad_never_ended_is_committed_when_it_holds_still(monkeypatch):
    fake = QuietVadMurf()
    finals = await _run_against(
        fake, [SleepFrame(sleep=0.3), *_audio_frames(3), SleepFrame(sleep=0.8)], monkeypatch
    )
    assert fake.finalizes == 1
    assert [f.text for f in finals] == ["हिंदी"]
    assert finals[0].finalized is True


@pytest.mark.asyncio
async def test_a_word_that_reaches_murf_after_an_empty_final_is_still_committed(monkeypatch):
    fake = QuietVadMurf(empty_first=True)
    finals = await _run_against(
        fake,
        [
            SleepFrame(sleep=0.3),
            VADUserStartedSpeakingFrame(),
            *_audio_frames(3),
            VADUserStoppedSpeakingFrame(),
            SleepFrame(sleep=0.9),
        ],
        monkeypatch,
    )
    assert fake.finalizes == 2  # the VAD's, answered empty, then our own
    assert [f.text for f in finals] == ["हिंदी"]


@pytest.mark.asyncio
async def test_nothing_is_committed_while_the_caller_is_still_speaking(monkeypatch):
    fake = QuietVadMurf()
    finals = await _run_against(
        fake,
        [SleepFrame(sleep=0.3), VADUserStartedSpeakingFrame(), *_audio_frames(3), SleepFrame(sleep=0.8)],
        monkeypatch,
    )
    assert fake.finalizes == 0
    assert finals == []


@pytest.mark.asyncio
async def test_a_turn_the_vad_ended_is_not_committed_twice(monkeypatch):
    fake = QuietVadMurf()
    finals = await _run_against(
        fake,
        [
            SleepFrame(sleep=0.3),
            VADUserStartedSpeakingFrame(),
            *_audio_frames(3),
            SleepFrame(sleep=0.05),
            VADUserStoppedSpeakingFrame(),
            SleepFrame(sleep=0.8),
        ],
        monkeypatch,
    )
    assert fake.finalizes == 1
    assert [f.text for f in finals] == ["हिंदी"]


@pytest.mark.asyncio
async def test_a_rejected_key_is_reported_once_and_stops():
    fake = FakeMurf(reject_key=True)
    async with serve(fake.handler, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        service = MurfSTTService(api_key="murf_secret", url=f"ws://127.0.0.1:{port}", sample_rate=8000)
        down, up = await run_test(
            service,
            frames_to_send=[SleepFrame(sleep=0.6)],
            expected_up_frames=None,
        )

    assert service._rejected_status == 401
    errors = [f for f in up if f.__class__.__name__ == "ErrorFrame"]
    assert len(errors) == 1
    assert "status 401" in errors[0].error
    assert "murf_secret" not in errors[0].error
