"""BotrixAI fixes made while merging upstream Dograh v1.50.

1. Inworld Realtime has no ``wait_for_input_ready`` (it sits outside
   upstream's RealtimeConversationMixin). v1.50's opening release called it
   unconditionally, which would have ended every Inworld Realtime call as a
   pipeline error right after it connected.
2. v1.50 live-updates the transcriber on an agent handover. Its Soniox delta
   reads a single ``language``; ours keeps a ``languages`` list, so the
   handover would have wiped the language hints. Soniox keeps the call's.
3. The post-call job became a list of retried steps; our wallet charge and
   Webhook Sync follow-up are steps in it, before the PBX write-back.
4. Tool announcements moved to a shared top-level ``messages`` list; the
   handler-tool sync writes that shape.
"""

import types
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from api.schemas.tool import HttpApiToolDefinition
from api.services.configuration.registry import SonioxSTTConfiguration
from api.services.pipecat.service_factory import get_stt_settings_update
from api.tests.test_greeting_interruption import _graph

# ── 1. Inworld Realtime opening ───────────────────────────────────────


def _realtime_engine(llm):
    from api.services.workflow.pipecat_engine import PipecatEngine

    graph = _graph()
    engine = PipecatEngine(workflow=graph, call_context_vars={}, workflow_run_id=1)
    engine._is_realtime = True
    engine.opening.input_gate = MagicMock(release=AsyncMock())
    engine.wait_for_generation_ready = AsyncMock(return_value=True)
    engine.end_call_with_reason = AsyncMock()
    engine.active_agent.llm = llm
    return engine


@pytest.mark.asyncio
async def test_realtime_service_without_readiness_hook_gets_the_callers_audio():
    inworld_like = types.SimpleNamespace()  # no wait_for_input_ready
    engine = _realtime_engine(inworld_like)

    await engine.release_opening_input()

    engine.opening.input_gate.release.assert_awaited_once()
    engine.end_call_with_reason.assert_not_awaited()


@pytest.mark.asyncio
async def test_realtime_service_with_the_hook_is_still_waited_for():
    ready = AsyncMock()
    engine = _realtime_engine(types.SimpleNamespace(wait_for_input_ready=ready))

    await engine.release_opening_input()

    ready.assert_awaited_once()
    engine.opening.input_gate.release.assert_awaited_once()
    engine.end_call_with_reason.assert_not_awaited()


# ── 2. Soniox across an agent handover ────────────────────────────────


def _soniox(languages):
    return SonioxSTTConfiguration.model_validate(
        {"provider": "soniox", "api_key": "k", "languages": languages}
    )


def test_soniox_keeps_the_calls_language_hints_on_a_handover():
    stt = types.SimpleNamespace(_settings=MagicMock())
    assert get_stt_settings_update(stt, _soniox(["hi", "en"]), _soniox(["mr"])) is None


# ── 3. Post-call steps ────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_post_call_steps_include_wallet_and_webhook_sync_before_pbx():
    from api.tasks import workflow_completion as wc

    order = []

    def step(name):
        async def run(*_args, **_kwargs):
            order.append(name)

        return run

    run = types.SimpleNamespace(
        extra={}, gathered_context={"mapped_call_disposition": "interested"}, workflow_id=3
    )
    db = MagicMock()
    db.get_workflow_run_with_context = AsyncMock(return_value=(run, 9))
    db.add_call_disposition_code = step("disposition")
    with (
        patch.object(wc, "db_client", db),
        patch.object(wc, "run_integrations_post_workflow_run", step("integrations")),
        patch.object(wc, "report_completed_workflow_run_platform_usage", step("billing")),
        patch.object(wc, "report_completed_workflow_run_wallet_usage", step("wallet")),
        patch.object(
            wc, "webhook_sync_calling", types.SimpleNamespace(call_finished=step("webhook_sync"))
        ),
        patch.object(wc, "sync_external_pbx_call_record", step("pbx")),
    ):
        await wc.process_workflow_completion(None, 5)

    assert order == [
        "disposition",
        "integrations",
        "billing",
        "wallet",
        "webhook_sync",
        "pbx",
    ]


@pytest.mark.asyncio
async def test_a_failing_post_call_step_does_not_stop_the_rest():
    from api.tasks import workflow_completion as wc

    order = []

    async def ok(name):
        order.append(name)

    async def boom(*_a, **_k):
        raise RuntimeError("Webhook Sync down")

    run = types.SimpleNamespace(extra={}, gathered_context={}, workflow_id=3)
    db = MagicMock(get_workflow_run_with_context=AsyncMock(return_value=(run, 9)))
    with (
        patch.object(wc, "db_client", db),
        patch.object(wc, "run_integrations_post_workflow_run", AsyncMock()),
        patch.object(wc, "report_completed_workflow_run_platform_usage", AsyncMock()),
        patch.object(wc, "report_completed_workflow_run_wallet_usage", AsyncMock()),
        patch.object(wc, "webhook_sync_calling", types.SimpleNamespace(call_finished=boom)),
        patch.object(wc, "sync_external_pbx_call_record", lambda _id: ok("pbx")),
    ):
        await wc.process_workflow_completion(None, 5)

    assert order == ["pbx"]


# ── 4. Handler tools in the new message format ────────────────────────


def test_handler_tool_sync_writes_the_shared_messages_list():
    from api.scripts.sync_handler_tools import _definition

    spec = {
        "name": "tank_lookup",
        "timeout_ms": 8000,
        "parameters": [],
        "preset_parameters": [],
        "custom_message": "Ek moment, main check kar rahi hoon.",
    }
    definition = _definition(spec, None)
    assert definition["messages"] == [
        {"event": "start", "type": "text", "text": "Ek moment, main check kar rahi hoon."}
    ]
    assert "customMessage" not in definition["config"]
    HttpApiToolDefinition.model_validate(
        {"type": "http_api", "messages": definition["messages"], "config": definition["config"]}
    )


def test_handler_tool_without_a_message_stays_silent():
    from api.scripts.sync_handler_tools import _definition

    spec = {"name": "x", "timeout_ms": 1000, "parameters": [], "preset_parameters": []}
    assert "messages" not in _definition(spec, None)


# ── 5. pipecat 1.15 signatures on our realtime services ───────────────


@pytest.mark.asyncio
async def test_gemini_38_tool_result_uses_pipecat_115_signature():
    """pipecat 1.15 calls _tool_result(..., is_final=, spoken=) and queues
    4-tuples; our old 3-argument override broke every Gemini 3.8 tool call."""
    from api.services.pipecat.realtime.gemini_live_38 import DograhGemini38LiveLLMService

    svc = DograhGemini38LiveLLMService(
        api_key="k", settings=DograhGemini38LiveLLMService.Settings(model="gemini-3.8-live")
    )
    assert "_tool_result" not in DograhGemini38LiveLLMService.__dict__
    session = MagicMock(send_tool_response=AsyncMock())
    svc._session = session
    svc._disconnecting = False
    delivered = await svc._tool_result(
        "call-1", "vectus_tank_lookup", {"output": "ok"}, is_final=True, spoken=True
    )
    assert delivered is True
    session.send_tool_response.assert_awaited_once()

    # Queued while reconnecting, then drained with the same flags.
    svc._session = None
    assert await svc._tool_result("call-2", "t", {"output": "x"}, is_final=True, spoken=False) is False
    assert svc._pending_tool_results["call-2"] == ("t", {"output": "x"}, True, False)


@pytest.mark.asyncio
async def test_inworld_accepts_the_direction_pipecat_now_passes():
    """pipecat 1.15's Inworld base calls _handle_context(context, direction)."""
    import inspect

    from api.services.pipecat.realtime.inworld_realtime import (
        DograhInworldRealtimeLLMService,
    )

    params = inspect.signature(DograhInworldRealtimeLLMService._handle_context).parameters
    assert "direction" in params
    params = inspect.signature(
        DograhInworldRealtimeLLMService._run_pending_node_transition_function_calls
    ).parameters
    assert "frame" in params


# ── 6. Agent-transfer tools saved before v1.50 (migration f7c2e9a1d4b8) ──


def _transfer_agent(**config):
    return {"schema_version": 1, "type": "transfer_agent", "config": {"workflow_id": 7, **config}}


def test_play_greeting_true_becomes_start_greeting_and_validates():
    from pydantic import TypeAdapter

    from api.alembic.versions.f7c2e9a1d4b8_transfer_agent_greeting_mode import convert
    from api.schemas.tool import ToolDefinition

    converted = convert(_transfer_agent(play_greeting=True))
    assert converted["config"] == {"workflow_id": 7, "greeting_mode": "start_greeting"}
    TypeAdapter(ToolDefinition).validate_python(converted)


def test_play_greeting_false_becomes_continue():
    from api.alembic.versions.f7c2e9a1d4b8_transfer_agent_greeting_mode import convert

    assert convert(_transfer_agent(play_greeting=False))["config"]["greeting_mode"] == "continue"


def test_an_existing_greeting_mode_wins_and_new_tools_are_untouched():
    from api.alembic.versions.f7c2e9a1d4b8_transfer_agent_greeting_mode import convert

    both = convert(_transfer_agent(play_greeting=True, greeting_mode="continue"))
    assert both["config"] == {"workflow_id": 7, "greeting_mode": "continue"}
    assert convert(_transfer_agent(greeting_mode="start_greeting")) is None


def test_downgrade_restores_play_greeting():
    from api.alembic.versions.f7c2e9a1d4b8_transfer_agent_greeting_mode import convert, restore

    for flag in (True, False):
        assert restore(convert(_transfer_agent(play_greeting=flag)))["config"] == {
            "workflow_id": 7,
            "play_greeting": flag,
        }
