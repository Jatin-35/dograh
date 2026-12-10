"""A Murf turn ends even when the local VAD never reports the caller stopping.

Murf runs in manual commit mode: it commits a turn only when asked, and we ask
when the VAD reports the caller stopped. A short word can reach Murf while the
VAD says nothing, as in call 1408 ("हिंदी" said over the greeting): the turn
then stayed open until the 5 s watchdog closed it empty, and the caller's
words were answered only after later speech.

These tests run the real Murf service in front of the real user aggregator and
speech-timeout stop strategy, against a fake Murf, and look at what the caller
experiences: when the turn stops and what text it carries.
"""

import asyncio
import json

import pytest
from pipecat.frames.frames import (
    InputAudioRawFrame,
    LLMContextFrame,
    UserStartedSpeakingFrame,
    UserStoppedSpeakingFrame,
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
from websockets.asyncio.server import serve

from api.services.pipecat.murf_stt import MurfSTTService
from api.services.pipecat.turn_stop_strategies import (
    DograhSpeechTimeoutUserTurnStopStrategy,
)

WATCHDOG_SECS = 1.5


class MurfThatHoldsAWord:
    """Hears a word, sends it as a partial, and commits only on Finalize."""

    def __init__(self, *, word="हिंदी", empty_first=False):
        self.word = word
        self.empty_first = empty_first
        self.finalizes = 0
        self.heard = False

    async def handler(self, websocket):
        await websocket.send(json.dumps({"type": "SessionStarted", "session_id": "s", "commit_mode": "manual"}))
        async for raw in websocket:
            if isinstance(raw, bytes):
                if not self.heard and not self.empty_first:
                    self.heard = True
                    await websocket.send(json.dumps(_partial(self.word)))
                continue
            message = json.loads(raw)
            if message["type"] != "Finalize":
                continue
            self.finalizes += 1
            if self.empty_first and self.finalizes == 1:
                # No speech yet when asked; the word reaches Murf just after.
                await websocket.send(json.dumps(_final("")))
                self.heard = True
                await websocket.send(json.dumps(_partial(self.word)))
            elif self.heard:
                self.heard = False
                await websocket.send(json.dumps(_final(self.word)))
            else:
                await websocket.send(json.dumps(_final("")))


def _partial(text):
    return {"type": "partial", "transcript": text, "rawEvent": {"event": "Update", "language": "hi"}}


def _final(text):
    return {
        "type": "final",
        "transcript": text,
        "rawEvent": {"event": "EndOfTurn", "trigger": "manual", "language": "hi", "words": []},
    }


def _audio(count):
    return [InputAudioRawFrame(audio=b"\x00\x00" * 160, sample_rate=8000, num_channels=1) for _ in range(count)]


async def _caller_says_a_word(fake, monkeypatch, *, idle_secs, wait):
    """Audio only: the VAD sends no start or stop. Returns the frames the bot side sees."""
    monkeypatch.setattr("api.services.pipecat.murf_stt.MURF_IDLE_FINALIZE_SECS", idle_secs)
    async with serve(fake.handler, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        stt = MurfSTTService(api_key="k", url=f"ws://127.0.0.1:{port}", sample_rate=8000)
        user = LLMContextAggregatorPair(
            LLMContext(),
            user_params=LLMUserAggregatorParams(
                user_turn_strategies=UserTurnStrategies(
                    # As during the greeting: one transcribed word opens the turn.
                    start=[MinWordsUserTurnStartStrategy(min_words=1)],
                    stop=[DograhSpeechTimeoutUserTurnStopStrategy()],
                ),
                user_turn_stop_timeout=WATCHDOG_SECS,
            ),
        ).user()
        down, _ = await run_test(
            Pipeline([stt, user]),
            frames_to_send=[SleepFrame(sleep=0.3), *_audio(3), SleepFrame(sleep=wait)],
        )
    return down


def _turn_text(down):
    """The caller text the turn handed to the LLM ('' when the turn was empty)."""
    for frame in down:
        if isinstance(frame, LLMContextFrame):
            messages = frame.context.get_messages()
            users = [m for m in messages if m.get("role") == "user"]
            if users:
                return str(users[-1]["content"])
    return ""


@pytest.mark.asyncio
async def test_a_word_the_vad_missed_still_ends_the_turn_with_its_text(monkeypatch):
    fake = MurfThatHoldsAWord()
    down = await _caller_says_a_word(fake, monkeypatch, idle_secs=0.3, wait=1.2)

    assert any(isinstance(f, UserStartedSpeakingFrame) for f in down)
    assert any(isinstance(f, UserStoppedSpeakingFrame) for f in down)
    assert fake.finalizes == 1
    assert "हिंदी" in _turn_text(down)


@pytest.mark.asyncio
async def test_a_word_that_arrives_after_an_empty_final_ends_the_turn_too(monkeypatch):
    fake = MurfThatHoldsAWord(empty_first=True)
    # Murf only gets asked once the VAD stops; send that stop through the service.
    monkeypatch.setattr("api.services.pipecat.murf_stt.MURF_IDLE_FINALIZE_SECS", 0.3)
    async with serve(fake.handler, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        stt = MurfSTTService(api_key="k", url=f"ws://127.0.0.1:{port}", sample_rate=8000)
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
        from pipecat.frames.frames import (
            VADUserStartedSpeakingFrame,
            VADUserStoppedSpeakingFrame,
        )

        down, _ = await run_test(
            Pipeline([stt, user]),
            frames_to_send=[
                SleepFrame(sleep=0.3),
                VADUserStartedSpeakingFrame(),
                *_audio(3),
                VADUserStoppedSpeakingFrame(),
                SleepFrame(sleep=1.4),
            ],
        )

    assert fake.finalizes == 2
    assert "हिंदी" in _turn_text(down)


@pytest.mark.asyncio
async def test_without_the_safety_net_the_same_word_leaves_the_turn_empty(monkeypatch):
    """The control: Murf's wait is so long it never fires, as before the fix."""
    fake = MurfThatHoldsAWord()
    down = await _caller_says_a_word(fake, monkeypatch, idle_secs=60, wait=WATCHDOG_SECS + 1.5)

    assert fake.finalizes == 0
    assert _turn_text(down) == ""  # the watchdog closed the turn with nothing in it


@pytest.mark.asyncio
async def test_the_turn_ends_soon_after_the_word(monkeypatch):
    fake = MurfThatHoldsAWord()
    loop = asyncio.get_event_loop()
    started = loop.time()
    down = await _caller_says_a_word(fake, monkeypatch, idle_secs=0.3, wait=1.5)
    assert "हिंदी" in _turn_text(down)
    # 0.3 s idle wait + the stop strategy's 0.6 s, well inside the 5 s watchdog.
    assert loop.time() - started < 4.0
