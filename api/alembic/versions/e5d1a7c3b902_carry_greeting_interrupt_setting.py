"""Carry BotrixAI's greeting-interrupt setting into upstream's.

Before v1.50, BotrixAI had its own start-node switch, ``allow_interrupt_greeting``
(off by default). Upstream v1.50 added ``allow_greeting_interrupt`` (on by
default) and a new greeting engine that reads only that one. Without this step,
every agent whose greeting was protected would become interruptible.

For every start node that has no ``allow_greeting_interrupt`` yet, this writes
the old value (``False`` when absent), in every saved agent version and in the
legacy ``workflows.workflow_definition`` copy. Nodes that already carry the new
field are left alone. Downgrade is a no-op: the old field is never removed.

Revision ID: e5d1a7c3b902
Revises: d6a83e2b19f0
"""

import copy
import json

import sqlalchemy as sa
from alembic import op

revision = "e5d1a7c3b902"
down_revision = "d6a83e2b19f0"
branch_labels = None
depends_on = None

NEW_FIELD = "allow_greeting_interrupt"
OLD_FIELD = "allow_interrupt_greeting"


def carry_over(definition):
    """Return the converted definition, or None when nothing changes."""
    if isinstance(definition, str):
        definition = json.loads(definition)
    if not isinstance(definition, dict):
        return None
    nodes = definition.get("nodes")
    if not isinstance(nodes, list):
        return None
    result = copy.deepcopy(definition)
    changed = False
    for node in result["nodes"]:
        if not isinstance(node, dict) or node.get("type") != "startCall":
            continue
        data = node.get("data")
        if not isinstance(data, dict) or NEW_FIELD in data:
            continue
        data[NEW_FIELD] = bool(data.get(OLD_FIELD, False))
        changed = True
    return result if changed else None


def _convert(connection, table: str, column: str) -> None:
    rows = connection.execute(
        sa.text(f"SELECT id, {column} AS definition FROM {table} ORDER BY id FOR UPDATE")
    ).mappings()
    for row in list(rows):
        converted = carry_over(row["definition"])
        if converted is None:
            continue
        connection.execute(
            sa.text(f"UPDATE {table} SET {column} = CAST(:definition AS json) WHERE id = :id"),
            {"definition": json.dumps(converted), "id": row["id"]},
        )


def upgrade() -> None:
    connection = op.get_bind()
    _convert(connection, "workflow_definitions", "workflow_json")
    _convert(connection, "workflows", "workflow_definition")


def downgrade() -> None:
    # The old field is kept on every node, so older code still reads it.
    pass
