"""Convert agent-transfer tools' play_greeting into v1.50's greeting_mode.

Upstream v1.50 (dograh-hq/dograh#917) replaced the transfer-agent tool's
``play_greeting`` flag with ``greeting_mode`` and made the config strict, but
shipped no migration, so a tool saved before v1.50 fails v1.50's validation
(found on the prod copy: one active "Transfer To Agent" tool). Upstream's own
runtime mapped the two the same way this does:

- ``play_greeting: true``  -> ``greeting_mode: "start_greeting"``
- ``play_greeting: false`` -> ``greeting_mode: "continue"``

An existing ``greeting_mode`` wins; ``play_greeting`` is always removed.
Downgrade restores ``play_greeting`` (``introduce_and_continue`` maps to false,
since the old flag only knew whether the greeting played).

Revision ID: f7c2e9a1d4b8
Revises: e5d1a7c3b902
"""

import copy
import json

import sqlalchemy as sa
from alembic import op

revision = "f7c2e9a1d4b8"
down_revision = "e5d1a7c3b902"
branch_labels = None
depends_on = None


def convert(definition):
    """Return the converted definition, or None when nothing changes."""
    if isinstance(definition, str):
        definition = json.loads(definition)
    if not isinstance(definition, dict):
        return None
    config = definition.get("config")
    if not isinstance(config, dict) or "play_greeting" not in config:
        return None
    result = copy.deepcopy(definition)
    config = result["config"]
    play_greeting = config.pop("play_greeting")
    if "greeting_mode" not in config:
        config["greeting_mode"] = "start_greeting" if play_greeting is not False else "continue"
    return result


def restore(definition):
    if isinstance(definition, str):
        definition = json.loads(definition)
    if not isinstance(definition, dict):
        return None
    config = definition.get("config")
    if not isinstance(config, dict) or "greeting_mode" not in config:
        return None
    result = copy.deepcopy(definition)
    config = result["config"]
    mode = config.pop("greeting_mode")
    config.pop("introduction", None)
    config["play_greeting"] = mode == "start_greeting"
    return result


def _run(fn) -> None:
    connection = op.get_bind()
    rows = connection.execute(
        sa.text(
            "SELECT id, definition FROM tools WHERE category = 'transfer_agent' "
            "ORDER BY id FOR UPDATE"
        )
    ).mappings()
    for row in list(rows):
        converted = fn(row["definition"])
        if converted is None:
            continue
        connection.execute(
            sa.text("UPDATE tools SET definition = CAST(:definition AS json) WHERE id = :id"),
            {"definition": json.dumps(converted), "id": row["id"]},
        )


def upgrade() -> None:
    _run(convert)


def downgrade() -> None:
    _run(restore)
