"""Gemini 4 Live on the separate provider, and Google Realtime defaulting to 3.8."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from google.genai.types import (
    Blob,
    Content,
    LiveServerContent,
    LiveServerMessage,
    Part,
)

from api.services.configuration.options.google import (
    GEMINI_LIVE_38_MODELS,
    GOOGLE_REALTIME_MODELS,
)
from api.services.configuration.registry import (
    GEMINI_LIVE_38_PROVIDER,
    REALTIME_PROVIDERS,
    GeminiLive38LLMConfiguration,
    GoogleRealtimeLLMConfiguration,
    ServiceProviders,
)
from api.services.pipecat.realtime.gemini_live import DograhGeminiLiveLLMService
from api.services.pipecat.realtime.gemini_live_38 import (
    DograhGemini38LiveLLMService,
    uses_38_semantics,
)


def _build(provider, model):
    from api.services.pipecat.service_factory import create_realtime_llm_service

    realtime = SimpleNamespace(
        provider=provider, model=model, api_key="k", voice="Puck", language="hi"
    )
    return create_realtime_llm_service(SimpleNamespace(realtime=realtime), None)


# ─── defaults and labels ───────────────────────────────────────────────────


def test_google_realtime_defaults_to_38_with_31_still_offered():
    assert GoogleRealtimeLLMConfiguration(api_key="k").model == "gemini-3.8-live"
    assert GOOGLE_REALTIME_MODELS == ("gemini-3.8-live", "gemini-3.1-flash-live-preview")


def test_separate_provider_is_gemini_4_live_with_38_still_offered():
    config = GeminiLive38LLMConfiguration(api_key="k")
    assert config.provider == ServiceProviders.GEMINI_LIVE_38
    assert config.model == "gemini-4-live"
    assert GEMINI_LIVE_38_MODELS == ("gemini-4-live", "gemini-3.8-live")
    # The internal id is unchanged, so saved agents keep resolving.
    assert ServiceProviders.GEMINI_LIVE_38.value == "gemini_live_38"
    assert ServiceProviders.GEMINI_LIVE_38.value in REALTIME_PROVIDERS
    assert GEMINI_LIVE_38_PROVIDER.title == "Gemini 4 Live"


def test_saved_38_agents_keep_their_model():
    config = GeminiLive38LLMConfiguration.model_validate(
        {"provider": "gemini_live_38", "api_key": "k", "model": "gemini-3.8-live"}
    )
    assert config.model == "gemini-3.8-live"


# ─── which service a model gets ────────────────────────────────────────────


@pytest.mark.parametrize(
    "model, expected",
    [
        ("gemini-3.1-flash-live-preview", False),
        ("gemini-2.5-flash-native-audio-preview-12-2025", False),
        ("gemini-3.8-live", True),
        ("models/gemini-3.8-live", True),
        ("gemini-4-live", True),
        ("gemini-3.8-live-extended-thinking", False),
        ("", False),
        (None, False),
    ],
)
def test_uses_38_semantics(model, expected):
    assert uses_38_semantics(model) is expected


@pytest.mark.parametrize(
    "provider, model, cls",
    [
        ("google_realtime", "gemini-3.8-live", DograhGemini38LiveLLMService),
        ("google_realtime", "gemini-3.1-flash-live-preview", DograhGeminiLiveLLMService),
        ("gemini_live_38", "gemini-4-live", DograhGemini38LiveLLMService),
        ("gemini_live_38", "gemini-3.8-live", DograhGemini38LiveLLMService),
        ("gemini_live_38", None, DograhGemini38LiveLLMService),
    ],
)
def test_factory_picks_the_service(provider, model, cls):
    service = _build(provider, model)
    assert type(service) is cls


def test_separate_provider_without_a_model_uses_4_live():
    assert _build("gemini_live_38", None)._settings.model.endswith("gemini-4-live")


# ─── Gemini 4 Live keeps the 3.x protocol ──────────────────────────────────


@pytest.mark.parametrize("model", ["gemini-4-live", "gemini-3.8-live"])
def test_4_live_counts_as_3x(model):
    service = _build("gemini_live_38", model)
    assert service._is_gemini_3 is True
    assert service._context_compaction_enabled in (True, False)  # no crash


def test_31_on_google_realtime_is_untouched():
    service = _build("google_realtime", "gemini-3.1-flash-live-preview")
    assert service._is_gemini_3 is True
    assert service._supports_non_blocking_tools is False


@pytest.mark.asyncio
async def test_4_live_gets_the_inference_nudge_after_the_greeting():
    """Without the 3.x " " nudge Gemini never starts the greeting (the silent call)."""
    service = _build("gemini_live_38", "gemini-4-live")
    session = SimpleNamespace(send_client_content=AsyncMock(), send_realtime_input=AsyncMock())
    service._session = session
    service._disconnecting = False
    service.push_error = AsyncMock()
    await service._create_initial_greeting_response("Namaste, Vectus se bol rahi hoon.")
    session.send_client_content.assert_awaited_once()
    session.send_realtime_input.assert_awaited_once_with(text=" ")


@pytest.mark.asyncio
async def test_4_live_sync_tools_are_declared_blocking():
    service = _build("gemini_live_38", "gemini-4-live")
    service.register_function("vectus_tank_lookup", AsyncMock())
    config = SimpleNamespace(
        tools=[{"function_declarations": [{"name": "vectus_tank_lookup", "parameters": {}}]}]
    )
    with patch(
        "pipecat.services.google.gemini_live.llm.GeminiLiveLLMService._connection_task_handler",
        AsyncMock(),
    ):
        await service._connection_task_handler(config)
    assert config.tools[0]["function_declarations"][0]["behavior"] == "BLOCKING"


# ─── several parts in one server message ───────────────────────────────────


def _audio_message(*chunks):
    return LiveServerMessage(
        server_content=LiveServerContent(
            model_turn=Content(
                role="model",
                parts=[Part(inline_data=Blob(data=c, mime_type="audio/pcm;rate=24000")) for c in chunks],
            )
        )
    )


@pytest.mark.asyncio
async def test_every_audio_part_in_one_message_is_handled():
    service = _build("gemini_live_38", "gemini-4-live")
    seen = []

    async def record(self, msg):
        seen.append([p.inline_data.data for p in msg.server_content.model_turn.parts])

    with patch.object(DograhGeminiLiveLLMService, "_handle_msg_model_turn", record):
        await service._handle_msg_model_turn(_audio_message(b"\x01\x00", b"\x02\x00", b"\x03\x00"))
    assert seen == [[b"\x01\x00"], [b"\x02\x00"], [b"\x03\x00"]]


@pytest.mark.asyncio
async def test_single_part_message_passes_straight_through():
    service = _build("gemini_live_38", "gemini-3.8-live")
    seen = []

    async def record(self, msg):
        seen.append(msg)

    message = _audio_message(b"\x01\x00")
    with patch.object(DograhGeminiLiveLLMService, "_handle_msg_model_turn", record):
        await service._handle_msg_model_turn(message)
    assert seen == [message]
