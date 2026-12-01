"""Our Soniox and Gemini 3.8 Live settings through v1.49's model catalog.

Saves each provider the way the new Models page does (a provider connection,
then a named model configuration), reads it back, refuses bad values, then
resolves the configuration and builds the call's service the way a call does,
checking what the provider would actually be sent. Replaces the tests of the
retired /organizations/model-configurations/v2 endpoints.
"""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from fastapi import FastAPI
from google.genai.types import StartSensitivity

from api.routes import model_connections as routes
from api.services.auth.depends import get_user
from api.services.configuration.model_connections import resolve_model_configuration
from api.services.pipecat.service_factory import (
    create_realtime_llm_service,
    create_stt_service,
    stt_uses_external_turns,
)
from api.tests.integrations._run_pipeline_helpers import create_workflow_run_rows
from api.tests.integrations.test_run_pipeline_turn_taking import _definition

pytestmark = pytest.mark.asyncio


def _app(user):
    app = FastAPI()
    app.include_router(routes.router)
    app.dependency_overrides[get_user] = lambda: SimpleNamespace(
        id=user.id,
        is_superuser=False,
        selected_organization_id=user.selected_organization_id,
        provider_id=user.provider_id,
    )
    return app


async def _call(user, method, path, **kwargs) -> httpx.Response:
    transport = httpx.ASGITransport(app=_app(user))
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        return await c.request(method, path, **kwargs)


@pytest.fixture
def no_key_check():
    # Saving a connection checks its keys with the provider; these are fake.
    with patch.object(routes, "validate_provider_connection_credentials", AsyncMock()):
        yield


async def _user(db_session, async_session, suffix):
    _, user, _ = await create_workflow_run_rows(
        db_session,
        async_session,
        workflow_definition=_definition(),
        name_prefix=f"Catalog {suffix}",
        provider_id_suffix=f"catalog-{suffix}",
    )
    return user


async def _connection(user, provider, key):
    resp = await _call(
        user,
        "POST",
        "/model-connections/provider-connections",
        json={"name": provider, "provider": provider, "credentials": {"api_key": key}},
    )
    assert resp.status_code == 201, resp.text
    assert key not in resp.text  # a saved key never comes back
    return resp.json()["uuid"]


async def _save(user, configuration):
    return await _call(
        user,
        "POST",
        "/model-connections/model-configurations",
        json={"name": "Agent setup", "configuration": configuration},
    )


async def _effective(user, configuration_uuid):
    resolved = await resolve_model_configuration(
        user.selected_organization_id,
        workflow_override={"model_configuration_uuid": configuration_uuid},
    )
    return resolved.effective


# ── Soniox ────────────────────────────────────────────────────────────────


async def _soniox_setup(user, **stt_settings):
    openai = await _connection(user, "openai", "sk-llm")
    soniox = await _connection(user, "soniox", "sk-soniox-test")
    return {
        "mode": "pipeline",
        "llm": {"provider_connection_uuid": openai, "settings": {"model": "gpt-4.1"}},
        "tts": {"provider_connection_uuid": openai, "settings": {}},
        "stt": {
            "provider_connection_uuid": soniox,
            "settings": {"model": "stt-rt-v5", **stt_settings},
        },
    }


async def _soniox_message(effective, *, keyterms=None):
    """The configuration message Soniox would receive on this call."""
    assert effective.stt.provider == "soniox", effective.stt.provider
    svc = create_stt_service(
        effective,
        SimpleNamespace(transport_in_sample_rate=8000),
        keyterms=keyterms,
        call_reference="run-1",
    )
    svc._sample_rate = 8000

    class _Socket:
        sent = []

        async def send(self, data):
            self.sent.append(data)

    socket = _Socket()
    connect = AsyncMock(return_value=socket)
    with patch("pipecat.services.websocket_service.websocket_connect", connect):
        await svc._connect_websocket()
    message = json.loads(socket.sent[0])
    message["_auth_header"] = connect.await_args.kwargs["additional_headers"]["Authorization"]
    return message, stt_uses_external_turns(effective)


async def test_soniox_settings_save_read_back_and_reach_soniox(db_session, async_session, no_key_check):
    user = await _user(db_session, async_session, "soniox")
    resp = await _save(
        user,
        await _soniox_setup(
            user,
            languages=["mr", "hi", "en"],
            strict_languages=True,
            domain_context="Think Gas PNG customer support",
        ),
    )
    assert resp.status_code == 201, resp.text
    uuid = resp.json()["uuid"]

    got = await _call(user, "GET", f"/model-connections/model-configurations/{uuid}")
    assert got.status_code == 200, got.text
    stt = got.json()["configuration"]["stt"]["settings"]
    assert stt["languages"] == ["mr", "hi", "en"]
    assert stt["strict_languages"] is True
    assert "sk-soniox-test" not in got.text

    message, external = await _soniox_message(
        await _effective(user, uuid), keyterms=["Think Gas", "BP number"]
    )
    assert message["_auth_header"] == "Bearer sk-soniox-test"
    assert "api_key" not in message
    assert sorted(message["language_hints"]) == ["en", "hi", "mr"]
    assert message["language_hints_strict"] is True
    assert message["context"]["general"] == [{"key": "domain", "value": "Think Gas PNG customer support"}]
    assert message["context"]["terms"] == ["Think Gas", "BP number"]
    assert message["sample_rate"] == 8000
    assert message["enable_endpoint_detection"] is False
    assert external is False


@pytest.mark.parametrize(
    "bad",
    [
        {"languages": ["hindi"]},
        {"strict_languages": True, "languages": []},
        {"max_endpoint_delay_ms": 100},
        {"endpoint_speed_level": 9},
        {"domain_context": "x" * 8001},
    ],
)
async def test_soniox_bad_values_are_refused(db_session, async_session, no_key_check, bad):
    user = await _user(db_session, async_session, f"soniox-bad-{abs(hash(json.dumps(bad))) % 10_000}")
    resp = await _save(user, await _soniox_setup(user, **bad))
    assert resp.status_code == 422, resp.text


# ── Gemini 3.8 Live ───────────────────────────────────────────────────────


async def _gemini_setup(user, **realtime_settings):
    google = await _connection(user, "google", "google-llm-key")
    gemini = await _connection(user, "gemini_live_38", "gemini-test-key")
    return {
        "mode": "realtime",
        "llm": {"provider_connection_uuid": google, "settings": {"model": "gemini-2.5-flash"}},
        "realtime": {
            "provider_connection_uuid": gemini,
            "settings": {
                "model": "gemini-3.8-live",
                "voice": "Callirrhoe",
                "language": "en-IN",
                **realtime_settings,
            },
        },
    }


async def _detection(effective):
    """What the call's Gemini session would ask Google for, or None."""
    service = create_realtime_llm_service(effective, None)
    with (
        patch.object(service, "_connection_task_handler", MagicMock()) as handler,
        patch.object(service, "create_task", MagicMock()),
        patch.object(service, "push_error", AsyncMock()) as push_error,
    ):
        await service._connect()
    push_error.assert_not_awaited()
    config = handler.call_args.kwargs["config"]
    if config.realtime_input_config is None:
        return None
    return config.realtime_input_config.automatic_activity_detection


async def test_gemini_38_barge_in_settings_save_and_reach_google(db_session, async_session, no_key_check):
    user = await _user(db_session, async_session, "gemini")
    resp = await _save(user, await _gemini_setup(user, interrupt_sensitivity="low", interrupt_min_speech_ms=400))
    assert resp.status_code == 201, resp.text
    uuid = resp.json()["uuid"]

    got = await _call(user, "GET", f"/model-connections/model-configurations/{uuid}")
    realtime = got.json()["configuration"]["realtime"]["settings"]
    assert realtime["interrupt_sensitivity"] == "low"
    assert realtime["interrupt_min_speech_ms"] == 400
    assert "gemini-test-key" not in got.text

    detection = await _detection(await _effective(user, uuid))
    assert detection.start_of_speech_sensitivity == StartSensitivity.START_SENSITIVITY_LOW
    assert detection.prefix_padding_ms == 400
    assert not detection.disabled


async def test_gemini_38_left_blank_sends_nothing(db_session, async_session, no_key_check):
    user = await _user(db_session, async_session, "gemini-blank")
    resp = await _save(user, await _gemini_setup(user))
    assert resp.status_code == 201, resp.text
    assert await _detection(await _effective(user, resp.json()["uuid"])) is None


@pytest.mark.parametrize(
    "bad",
    [
        {"interrupt_sensitivity": "high"},
        {"interrupt_sensitivity": "LOW"},
        {"interrupt_min_speech_ms": 50},
        {"interrupt_min_speech_ms": 5000},
        {"interrupt_min_speech_ms": "abc"},
    ],
)
async def test_gemini_38_bad_values_are_refused(db_session, async_session, no_key_check, bad):
    user = await _user(db_session, async_session, f"gemini-bad-{abs(hash(json.dumps(bad))) % 10_000}")
    resp = await _save(user, await _gemini_setup(user, **bad))
    assert resp.status_code == 422, resp.text
