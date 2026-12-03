"""Gemini 3.8 Live, kept apart from the Gemini 3.1 path.

The 3.8 Live family changed how it runs tools, and the pipecat we ship
(dograh-hq/pipecat at the v1.5 merge) predates that. Rather than upgrade
pipecat for the whole app, this service carries the 3.8-specific behaviour,
ported from pipecat v1.12 (``GeminiLiveLLMService._tag_tool_behaviors`` and
``_tool_result``), and is selected only through its own provider
(``ServiceProviders.GEMINI_LIVE_38``). The Gemini 3.1 provider and
``DograhGeminiLiveLLMService`` are untouched.

What differs on 3.8:

- **Tools default to NON_BLOCKING.** Without an explicit ``BLOCKING``
  declaration, 3.8 keeps talking while a tool runs and answers before the
  result lands — on a Vectus call it invented the Area Manager instead of
  waiting for ``vectus_area_manager_lookup``. Synchronous tools are declared
  ``BLOCKING``; tools registered with ``cancel_on_interruption=False`` stay
  ``NON_BLOCKING`` (with the ``WHEN_IDLE`` scheduling hint on their results).
- **No nudge after a tool result.** Older 3.x needed a blank realtime-input
  nudge to continue after a tool response; 3.8 continues on its own, and the
  extra input can read as a new user turn. pipecat 1.15 no longer sends it,
  so this needs no override any more.

Only plain (fast-mode) models are supported here. The extended-thinking
variants run every tool NON_BLOCKING and report ``interaction_status``.

**Gemini 4 Live** (``gemini-4-live``) runs here too, in its default fast mode
(no ``thinking_level``), which Google documents as keeping 3.8's turn lifecycle
and BLOCKING tool calls. Two things differ from 3.8:

- pipecat's ``_is_gemini_3`` checks the major version is exactly 3, so a 4.x
  model fell back to Gemini 2.5 behaviour: no realtime-input nudge after the
  greeting/seed (the call sat silent), a padded user seed turn, and context
  compaction switched off. 4.x keeps 3.x's protocol, so it counts as 3.x here.
- 4 Live can put several parts in one server message (3.8 sent one), and
  pipecat reads only the first, which would drop audio. Each part is handled.
"""

from __future__ import annotations

import re
from typing import Any

from loguru import logger

from api.services.pipecat.realtime.gemini_live import DograhGeminiLiveLLMService

DEFAULT_MODEL = "gemini-4-live"


def uses_38_semantics(model: str | None) -> bool:
    """Whether a Gemini Live model needs this service (3.8 and newer, fast mode)."""
    match = re.search(r"gemini(?:-[a-z]+)*-(\d+)(?:\.(\d+))?", model or "")
    if not match or "thinking" in (model or ""):
        return False
    return (int(match.group(1)), int(match.group(2) or 0)) >= (3, 8)


def tag_tool_behaviors(tools: Any, is_async) -> int:
    """Declare each function ``BLOCKING`` or ``NON_BLOCKING`` for 3.8.

    ``is_async(name)`` says whether the tool was registered with
    ``cancel_on_interruption=False``. Returns how many declarations were
    tagged. Mutates ``tools`` (Gemini's dict form) in place.
    """
    tagged = 0
    if not isinstance(tools, list):
        return tagged
    for tool in tools:
        if not isinstance(tool, dict):
            continue
        decls = tool.get("function_declarations")
        if not isinstance(decls, list):
            continue
        for decl in decls:
            if not isinstance(decl, dict):
                continue
            name = decl.get("name")
            if not isinstance(name, str):
                continue
            decl["behavior"] = "NON_BLOCKING" if is_async(name) else "BLOCKING"
            tagged += 1
    return tagged


class DograhGemini38LiveLLMService(DograhGeminiLiveLLMService):
    """``DograhGeminiLiveLLMService`` with Gemini 3.8 Live tool semantics."""

    @property
    def _is_gemini_3(self) -> bool:
        # Gemini 4 Live speaks the 3.x Live protocol (see module docstring);
        # pipecat's check is ``major == 3`` and would treat it as 2.5.
        version = self._gemini_version
        return version is not None and version[0] >= 3

    async def _handle_msg_model_turn(self, msg):
        # pipecat handles only parts[0]; Gemini 4 Live can send several parts
        # (e.g. several audio chunks) in one message.
        model_turn = msg.server_content.model_turn if msg.server_content else None
        parts = (model_turn.parts or []) if model_turn else []
        if len(parts) <= 1:
            return await super()._handle_msg_model_turn(msg)
        for part in parts:
            single = msg.model_copy(
                update={
                    "server_content": msg.server_content.model_copy(
                        update={"model_turn": model_turn.model_copy(update={"parts": [part]})}
                    )
                }
            )
            await super()._handle_msg_model_turn(single)

    @property
    def _supports_non_blocking_tools(self) -> bool:
        # 3.8 supports NON_BLOCKING declarations and the scheduling hint on
        # results (older 3.x did not, which is what the parent assumes for any
        # gemini-3 model).
        return True

    async def _connection_task_handler(self, config):
        # The finished LiveConnectConfig, just before the session opens: make
        # every synchronous tool BLOCKING, since 3.8 would otherwise run it in
        # the background and answer without the result.
        tagged = tag_tool_behaviors(getattr(config, "tools", None), self._function_is_async)
        if tagged:
            logger.debug(f"{self}: declared behavior on {tagged} Gemini 3.8 tool(s)")
        return await super()._connection_task_handler(config)

    # pipecat 1.15's own _tool_result sends no continuation nudge and carries
    # is_final/spoken (results queued during a reconnect keep both), so the
    # nudge-less override this class used to carry is gone.
