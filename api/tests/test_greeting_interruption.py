"""The start node's greeting-interruption switch after the v1.50 upgrade.

Before v1.50 BotrixAI had its own switch, ``allow_interrupt_greeting``, and
muted the caller for the whole greeting when it was off. v1.50 brought
upstream's greeting engine and its switch, ``allow_greeting_interrupt`` (with
``greeting_interrupt_min_words``). The user chose to keep each agent's setting
on the new engine ("option A", 2026-12-02):

- migration e5d1a7c3b902 copies the old value into the new field;
- the new field is off by default, as ours was;
- the old field is still accepted but hidden from the editor;
- no call mutes the caller for the greeting any more: a protected greeting
  plays to the end and what the caller said during it is answered after.

The full-pipeline behaviour is covered in
``integrations/test_run_pipeline_greeting_interrupt.py``.
"""

import json

from pipecat.turns.user_mute import (
    CallbackUserMuteStrategy,
    FunctionCallUserMuteStrategy,
    MuteUntilFirstBotCompleteUserMuteStrategy,
)

from api.alembic.versions.e5d1a7c3b902_carry_greeting_interrupt_setting import (
    carry_over,
)
from api.services.pipecat.run_pipeline import _create_user_mute_strategies
from api.services.workflow.dto import (
    EdgeDataDTO,
    EndCallNodeData,
    Position,
    ReactFlowDTO,
    RFEdgeDTO,
    RFNodeDTO,
    StartCallNodeData,
)
from api.services.workflow.node_specs import all_specs
from api.services.workflow.pipecat_engine import PipecatEngine
from api.services.workflow.workflow_graph import WorkflowGraph


def _graph(**start_fields) -> WorkflowGraph:
    start_data = {
        "name": "Start Call",
        "prompt": "Greet the caller.",
        "add_global_prompt": False,
        "greeting_type": "text",
        "greeting": "Welcome to Think Gas!",
        **start_fields,
    }
    return WorkflowGraph(
        ReactFlowDTO(
            nodes=[
                RFNodeDTO(
                    id="start",
                    type="startCall",
                    position=Position(x=0, y=0),
                    data=StartCallNodeData(**start_data),
                ),
                RFNodeDTO(
                    id="end",
                    type="endCall",
                    position=Position(x=0, y=200),
                    data=EndCallNodeData(name="End Call", prompt="Say bye."),
                ),
            ],
            edges=[
                RFEdgeDTO(
                    id="start-end",
                    source="start",
                    target="end",
                    data=EdgeDataDTO(label="End", condition="When done"),
                )
            ],
        )
    )


def _stored(*start_nodes_data, extra_nodes=()) -> dict:
    """A saved workflow definition as it sits in the database."""
    nodes = [
        {"id": f"s{i}", "type": "startCall", "data": dict(data)}
        for i, data in enumerate(start_nodes_data)
    ]
    return {"nodes": nodes + list(extra_nodes), "edges": []}


# ── Defaults and parsing ──────────────────────────────────────────────


def test_new_switch_defaults_off_like_ours_did():
    assert StartCallNodeData(name="Start", prompt="p").allow_greeting_interrupt is False
    assert _graph().nodes["start"].allow_greeting_interrupt is False


def test_new_switch_and_word_count_reach_the_graph():
    node = _graph(allow_greeting_interrupt=True, greeting_interrupt_min_words=1).nodes[
        "start"
    ]
    assert node.allow_greeting_interrupt is True
    assert node.greeting_interrupt_min_words == 1


def test_old_field_is_still_accepted_so_saved_agents_validate():
    data = StartCallNodeData(name="Start", prompt="p", allow_interrupt_greeting=True)
    assert data.allow_interrupt_greeting is True
    saved = json.loads(json.dumps(data.model_dump()))
    assert StartCallNodeData.model_validate(saved).allow_interrupt_greeting is True


def test_editor_shows_one_switch_and_hides_the_old_one():
    spec = next(s for s in all_specs() if s.name == "startCall")
    names = [p.name for p in spec.properties]
    assert "allow_interrupt_greeting" not in names
    assert names.index("greeting_interrupt_min_words") == (
        names.index("allow_greeting_interrupt") + 1
    )
    prop = next(p for p in spec.properties if p.name == "allow_greeting_interrupt")
    assert prop.default is False


# ── Migration e5d1a7c3b902 ────────────────────────────────────────────


def test_migration_carries_each_agents_value_over():
    converted = carry_over(
        _stored(
            {"name": "on", "allow_interrupt_greeting": True},
            {"name": "off", "allow_interrupt_greeting": False},
            {"name": "never set"},
        )
    )
    values = [n["data"]["allow_greeting_interrupt"] for n in converted["nodes"]]
    assert values == [True, False, False]
    # The old field stays, so a rollback to v1.49 still reads it.
    assert converted["nodes"][0]["data"]["allow_interrupt_greeting"] is True


def test_migration_never_overrides_a_value_already_set():
    stored = _stored(
        {"allow_interrupt_greeting": False, "allow_greeting_interrupt": True},
    )
    assert carry_over(stored) is None


def test_migration_leaves_other_nodes_and_odd_rows_alone():
    agent = {"id": "a", "type": "agentNode", "data": {"allow_interrupt_greeting": True}}
    converted = carry_over(_stored({"allow_interrupt_greeting": True}, extra_nodes=[agent]))
    assert "allow_greeting_interrupt" not in converted["nodes"][1]["data"]
    assert carry_over({}) is None
    assert carry_over({"nodes": "not a list"}) is None
    assert carry_over(None) is None


def test_migration_reads_definitions_stored_as_text_and_is_idempotent():
    once = carry_over(json.dumps(_stored({"allow_interrupt_greeting": True})))
    assert once["nodes"][0]["data"]["allow_greeting_interrupt"] is True
    assert carry_over(once) is None


def test_migrated_agent_runs_with_its_old_setting():
    on = carry_over(_stored({"name": "Start", "prompt": "p", "allow_interrupt_greeting": True}))
    data = StartCallNodeData(**on["nodes"][0]["data"])
    assert data.allow_greeting_interrupt is True


# ── No greeting mute any more ─────────────────────────────────────────


def _engine(**start_fields) -> PipecatEngine:
    graph = _graph(**start_fields)
    engine = PipecatEngine(workflow=graph, call_context_vars={}, workflow_run_id=1)
    engine.active_agent.current_node = graph.nodes[graph.start_node_id]
    return engine


def test_no_call_mutes_the_caller_for_the_greeting():
    for allow in (False, True):
        strategies = _create_user_mute_strategies(
            _engine(allow_greeting_interrupt=allow), None
        )
        assert not any(
            isinstance(s, MuteUntilFirstBotCompleteUserMuteStrategy) for s in strategies
        )
        assert [type(s) for s in strategies] == [
            FunctionCallUserMuteStrategy,
            CallbackUserMuteStrategy,
        ]
