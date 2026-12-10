"""A Soniox turn ends even when the local VAD never reports the caller stopping.

With our own turn detection Soniox commits a turn only when we send ``finalize``,
and we send it when the VAD reports the caller stopped. A short word can reach
Soniox while the VAD says nothing, so the text sat uncommitted. The service now
asks for the commit itself once the text has held still.
"""

import asyncio
import json
from unittest.mock import AsyncMock, patch

import pytest
from pipecat.frames.frames import (
    InputAudioRawFrame,
    TranscriptionFrame,
    VADUserStartedSpeakingFrame,
    VADUserStoppedSpeakingFrame,
)
from pipecat.pipeline.pipeline import Pipeline
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.aggregators.llm_response_universal import (
    LLMContextAggregatorPair,
    LLMUserAggregatorParams,
)
from pipecat.tests.utils import SleepFrame, run_test
from pipecat.turns.user_start import MinWordsUserTurnStartStrategy
from pipecat.turns.user_turn_strategies import UserTurnStrategies

from api.services.pipecat.turn_stop_strategies import (
    DograhSpeechTimeoutUserTurnStopStrategy,
)
from api.tests.test_soniox_provider import FakeSoniox, _service, _tokens

FINALIZE = '{"type": "finalize"}'
WATCHDOG_SECS = 1.5


class SonioxThatHoldsAWord(FakeSoniox):
    """Sends a word as non-final tokens; ``finalize`` commits it (<fin> + final)."""

    def __init__(self, word="हिंदी"):
        super().__init__()
        self.word = word
        self.finalizes = 0

    async def send(self, data):
        await super().send(data)
        if data == FINALIZE:
            self.finalizes += 1
            self.reply(_tokens((self.word, True), ("<fin>", True)))


def _audio(count):
    return [InputAudioRawFrame(audio=b"\x00\x00" * 160, sample_rate=8000, num_channels=1) for _ in range(count)]


async def _run(fake, frames, monkeypatch, *, idle_secs, speak_at=0.3, **service):
    monkeypatch.setattr("api.services.pipecat.soniox_stt.SONIOX_IDLE_FINALIZE_SECS", idle_secs)
    svc = _service(**service)
    fake.ping = AsyncMock()

    async def hear_the_word():
        await asyncio.sleep(speak_at)
        fake.reply(_tokens((fake.word, False)))

    with patch("pipecat.services.websocket_service.websocket_connect", AsyncMock(return_value=fake)):
        speaker = asyncio.create_task(hear_the_word())
        down, _ = await run_test(Pipeline([svc]), frames_to_send=frames)
        await speaker
    return svc, down


@pytest.mark.asyncio
async def test_text_the_vad_never_ended_is_committed_when_it_holds_still(monkeypatch):
    fake = SonioxThatHoldsAWord()
    _, down = await _run(fake, [SleepFrame(sleep=0.3), *_audio(3), SleepFrame(sleep=1.2)], monkeypatch, idle_secs=0.3)
    assert fake.sent.count(FINALIZE) == 1
    finals = [f for f in down if isinstance(f, TranscriptionFrame)]
    assert [f.text for f in finals] == ["हिंदी"]
    assert finals[0].finalized is True


@pytest.mark.asyncio
async def test_nothing_is_committed_while_the_caller_is_still_speaking(monkeypatch):
    fake = SonioxThatHoldsAWord()
    await _run(
        fake,
        [SleepFrame(sleep=0.2), VADUserStartedSpeakingFrame(), *_audio(3), SleepFrame(sleep=1.2)],
        monkeypatch,
        idle_secs=0.3,
    )
    assert fake.sent.count(FINALIZE) == 0


@pytest.mark.asyncio
async def test_a_turn_the_vad_ended_is_committed_once(monkeypatch):
    fake = SonioxThatHoldsAWord()
    await _run(
        fake,
        [
            SleepFrame(sleep=0.2),
            VADUserStartedSpeakingFrame(),
            *_audio(3),
            SleepFrame(sleep=0.2),
            VADUserStoppedSpeakingFrame(),
            SleepFrame(sleep=1.0),
        ],
        monkeypatch,
        idle_secs=0.3,
    )
    assert fake.sent.count(FINALIZE) == 1


@pytest.mark.asyncio
async def test_soniox_turn_detection_is_left_alone(monkeypatch):
    """With Soniox ending turns itself there is nothing for us to commit."""
    fake = SonioxThatHoldsAWord()
    await _run(
        fake,
        [SleepFrame(sleep=0.3), *_audio(3), SleepFrame(sleep=1.2)],
        monkeypatch,
        idle_secs=0.3,
        use_soniox_turn_detection=True,
    )
    assert fake.sent.count(FINALIZE) == 0


@pytest.mark.asyncio
async def test_the_caller_turn_ends_with_the_word_instead_of_the_watchdog(monkeypatch):
    fake = SonioxThatHoldsAWord()
    monkeypatch.setattr("api.services.pipecat.soniox_stt.SONIOX_IDLE_FINALIZE_SECS", 0.3)
    svc = _service()
    fake.ping = AsyncMock()
    user = LLMContextAggregatorPair(
        LLMContext(),
        user_params=LLMUserAggregatorParams(
            user_turn_strategies=UserTurnStrategies(
                start=[MinWordsUserTurnStartStrategy(min_words=1)],
                stop=[DograhSpeechTimeoutUserTurnStopStrategy()],
            ),
            user_turn_stop_timeout=WATCHDOG_SECS,
        ),
    ).user()

    async def hear_the_word():
        await asyncio.sleep(0.3)
        fake.reply(_tokens((fake.word, False)))

    with patch("pipecat.services.websocket_service.websocket_connect", AsyncMock(return_value=fake)):
        speaker = asyncio.create_task(hear_the_word())
        down, _ = await run_test(
            Pipeline([svc, user]),
            frames_to_send=[SleepFrame(sleep=0.3), *_audio(3), SleepFrame(sleep=1.6)],
        )
        await speaker

    texts = [
        str(m["content"])
        for f in down
        if f.__class__.__name__ == "LLMContextFrame"
        for m in f.context.get_messages()
        if m.get("role") == "user"
    ]
    assert any("हिंदी" in t for t in texts)
    assert fake.finalizes == 1
    assert json.loads(fake.sent[0])["enable_endpoint_detection"] is False
