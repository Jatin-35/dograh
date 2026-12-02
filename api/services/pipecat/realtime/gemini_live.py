"""Dograh subclass of pipecat's Gemini Live LLM service.

Layers Dograh engine integration quirks onto upstream-pristine
:class:`GeminiLiveLLMService`:

- **Deferred connect.** Connection is held back until ``system_instruction``
  is set via :meth:`_update_settings`, so pre-call-fetch template variables
  land before the live session opens.
- **Reconnect on node transitions.** Gemini Live cannot update
  ``system_instruction`` mid-session, so a setting change triggers a
  reconnect (deferred until the bot turn ends if currently responding).
- **Node-transition deferral.** A lone transition waits for playback;
  mixed batches run immediately and interruptions discard queued transitions.
- **Silent audio while muted.** The shared conversation mixin replaces muted
  caller audio while preserving Gemini's readiness and activity windows.
- **TTSSpeakFrame as greeting trigger.** The engine queues a TTSSpeakFrame
  to kick off the first response after node setup; the service intercepts
  it and runs the initial-context path.
- **Silent open after a recorded greeting.** A configured audio greeting is
  played straight to the transport, so the engine opens the session through
  the shared mixin instead. The seed must not request a turn, or Gemini
  greets the caller a second time.
"""

import asyncio
import contextvars
import os
from typing import Any, cast

from google.genai.types import Content, ContentDict, LiveServerMessage, Part
from loguru import logger

from api.services.pipecat.gemini_json_schema_adapter import (
    DograhGeminiLiveJSONSchemaAdapter,
)
from api.services.pipecat.realtime.conversation import (
    RealtimeConversationMixin,
    opening_request,
)
from api.services.pipecat.realtime.static_greeting import format_static_greeting_prompt
from pipecat.frames.frames import (
    BotStoppedSpeakingFrame,
    Frame,
    FunctionCallFromLLM,
)
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.frame_processor import FrameDirection
from pipecat.services.google.gemini_live.llm import GeminiLiveLLMService
from pipecat.utils.tracing.service_decorators import traced_gemini_live

# Gemini Live bills the whole accumulated context on every model turn, and holds
# spoken history in the session as audio — far more tokens than the equivalent
# transcript, at four times the per-token price. A reconnect reseeds the fresh
# session from LLMContext, which holds text, so refreshing the session once the
# context passes this many tokens trades one reconnect for a much cheaper
# context from there on.
#
# Off by default: the refresh costs a reconnect (~1s on this pipeline), during
# which the user hears no difference but the bot is not listening. Measure that
# gap on a test call before turning it on, and pick a trigger high enough that it
# fires once on a long call rather than every few turns.
CONTEXT_COMPACTION_TRIGGER_TOKENS = int(
    os.getenv("GEMINI_LIVE_CONTEXT_COMPACTION_TRIGGER_TOKENS", "0")
)

# Cap on user audio held during a compaction refresh. Sized well past the
# expected reconnect so a stalled one sheds the oldest audio instead of growing
# without bound. ~5s of 16 kHz mono PCM.
MAX_COMPACTION_BUFFERED_AUDIO_BYTES = 16_000 * 2 * 5

# Server-side sliding-window compression. Bounds growth between compactions and
# lifts Gemini's 15-minute cap on uncompressed audio sessions. 0 disables.
COMPRESSION_TRIGGER_TOKENS = int(
    os.getenv("GEMINI_LIVE_COMPRESSION_TRIGGER_TOKENS", "16000")
)

# The connection epoch a connection's background loop was started under. Each
# connection runs in its own asyncio task, and a task gets its own copy of a
# context variable, so every loop can tell whether it has been superseded
# without changing upstream's loop. See _handle_connection_error.
_LOOP_CONNECTION_EPOCH: contextvars.ContextVar[int | None] = contextvars.ContextVar(
    "gemini_live_loop_connection_epoch", default=None
)


class DograhGeminiLiveLLMService(RealtimeConversationMixin, GeminiLiveLLMService):
    """Gemini Live with Dograh engine integration quirks. See module docstring."""

    # Gemini input transcription is delivered independently from tool calls.
    # Give late transcription messages a small window to arrive before running
    # a node-transition function and tearing down the current Live connection.
    _NODE_TRANSITION_TRANSCRIPTION_GRACE_SECONDS = 0.5

    # Route tool schemas through Gemini's ``parameters_json_schema`` field so
    # MCP/imported tools that use JSON Schema keywords (``const``, ``not``,
    # nested ``anyOf``) rejected by the strict ``Schema`` model are accepted.
    # Mirrors the non-realtime ``DograhGoogleLLMService`` fix. The Live variant
    # also sends tool-call history as text when a fresh session is seeded (see
    # DograhGeminiLiveJSONSchemaAdapter). ``DograhGeminiLiveVertexLLMService``
    # and the 3.8 service inherit this via MRO.
    adapter_class = DograhGeminiLiveJSONSchemaAdapter

    @property
    def opening_input_ready(self) -> bool:
        return bool(self._session and self._ready_for_realtime_input)

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self._transcription_grace_calls: list[FunctionCallFromLLM] = []
        self._transcription_grace_generation = 0
        # Text greeting captured from the first TTSSpeakFrame while the Gemini
        # session is still connecting.
        self._pending_initial_greeting_text: str | None = None
        # Greeting a recording already delivered, held until a session exists.
        # A 1-tuple, because the transcript itself may legitimately be None.
        self._pending_prerecorded_greeting: tuple[str | None] | None = None
        self._transition_function_call_task: asyncio.Task | None = None
        # Intentional node changes use a fresh, context-seeded connection rather
        # than a potentially stale session-resumption handle. The new connection
        # remains gated until the function-call result has landed in LLMContext.
        self._awaiting_node_transition_context: bool = False
        self._node_transition_context_received: bool = False
        self._node_transition_context_seed_started: bool = False
        # Cost compaction: set when the reported prompt size crosses the trigger,
        # acted on at the next safe point (bot turn ended, user not speaking).
        # Stays set until a compaction actually runs, so a skipped turn is
        # retried rather than dropped.
        self._context_compaction_pending: bool = False
        self._awaiting_context_compaction_seed: bool = False
        # User audio captured while the compaction reconnect is in flight.
        # Upstream discards audio whenever the session is down, so we hold it
        # here and replay it once the fresh session is seeded.
        self._compaction_audio_frames: list[Any] = []
        self._compaction_audio_bytes: int = 0
        # Advanced by every _disconnect(); a connection loop started under an
        # older value has been superseded. See _handle_connection_error.
        self._connection_epoch: int = 0
        # Set only by the base class's transient-error reconnect path. Dograh
        # pre-populates ``_context`` before its first Live session, so context
        # presence alone cannot distinguish an initial connection from a
        # reconnect that needs history re-seeding.
        self._reconnecting_after_error: bool = False

    # ------------------------------------------------------------------
    # Hooks from upstream GeminiLiveLLMService
    # ------------------------------------------------------------------

    def _should_connect_on_start(self) -> bool:
        # Hold the connection until the engine sets a system_instruction. This
        # lets pre-call fetch populate template variables first.
        return bool(self._settings.system_instruction)

    def _requires_node_transition_context_aggregation(self) -> bool:
        # A node transition replaces the current Gemini Live connection and
        # seeds the new one from our local LLMContext. Wait for the upstream
        # user aggregator to commit any final TranscriptionFrame before
        # set_node() changes the prompt and starts that reconnect.
        return True

    async def cleanup(self) -> None:
        """Cancel a delayed transition before tearing down the Live session."""
        if self._transition_function_call_task:
            await self.cancel_task(self._transition_function_call_task)
            self._transition_function_call_task = None
        self._discard_compaction_audio()
        await super().cleanup()

    async def _handle_changed_settings(self, changed: dict[str, Any]) -> set[str]:
        if "system_instruction" not in changed:
            return set()

        # The first node configures the initial session; later nodes reconnect
        # with the updated prompt and tools.
        if not self._session:
            # First-time setting after deferred-connect.
            await self._connect()
        else:
            await self._reconnect_for_node_transition()
        return {"system_instruction"}

    async def _run_or_defer_function_calls(
        self, function_calls_llm: list[FunctionCallFromLLM]
    ):
        task = self._transition_function_call_task
        if task is not None and not task.done() and self._transcription_grace_calls:
            # A second tool makes this a mixed batch even if playback already
            # ended and the transition is only waiting for input transcription.
            if (
                self._transcription_grace_generation
                == self._workflow_tool_deferral.generation
            ):
                function_calls_llm = (
                    self._transcription_grace_calls + function_calls_llm
                )
            await self.cancel_task(task)
        await self._workflow_tool_deferral.submit(
            function_calls_llm,
            speaking=self._bot_is_responding or self._workflow_bot_is_speaking,
            dispatch=self._dispatch_workflow_tool_calls,
        )

    async def _dispatch_workflow_tool_calls(self, function_calls):
        if self._workflow_tool_deferral.is_single_transition(function_calls):
            self._schedule_node_transition_function_calls(function_calls)
        else:
            await self.run_function_calls(function_calls)

    def _schedule_node_transition_function_calls(
        self, function_calls_llm: list[FunctionCallFromLLM]
    ) -> None:
        """Run transition calls after late input transcription has settled."""
        if (
            self._transition_function_call_task
            and not self._transition_function_call_task.done()
        ):
            logger.warning(
                f"{self}: node-transition function call already pending; "
                "ignoring duplicate batch"
            )
            return

        generation = self._workflow_tool_deferral.generation
        self._transcription_grace_calls = function_calls_llm
        self._transcription_grace_generation = generation

        async def _run_after_transcription_grace() -> None:
            try:
                await asyncio.sleep(self._NODE_TRANSITION_TRANSCRIPTION_GRACE_SECONDS)
                if generation != self._workflow_tool_deferral.generation:
                    return
                await self._flush_pending_user_transcription()
                if generation == self._workflow_tool_deferral.generation:
                    # After dispatch starts this batch must not be cancelled
                    # and replayed when another tool arrives.
                    self._transcription_grace_calls = []
                    await self.run_function_calls(function_calls_llm)
            finally:
                self._transition_function_call_task = None
                self._transcription_grace_calls = []

        self._transition_function_call_task = self.create_task(
            _run_after_transcription_grace(),
            name=f"{self}::node-transition-function-calls",
        )

    async def _flush_pending_user_transcription(self) -> None:
        """Publish any punctuationless user transcript before a node handoff."""
        if self._transcription_timeout_task:
            if not self._transcription_timeout_task.done():
                await self.cancel_task(self._transcription_timeout_task)
            self._transcription_timeout_task = None

        if not self._user_transcription_buffer:
            return

        text = self._user_transcription_buffer
        self._user_transcription_buffer = ""
        logger.debug(
            f"{self}: flushing pending user transcription before node transition"
        )
        await self._push_user_transcription(text, result=None)

    # ------------------------------------------------------------------
    # State-transition side effects
    # ------------------------------------------------------------------

    async def _set_bot_is_responding(self, responding: bool):
        was_responding = self._bot_is_responding
        await super()._set_bot_is_responding(responding)
        if was_responding and not responding and self._workflow_playback_stopped:
            await self._run_pending_node_transition_function_calls()
            await self._maybe_compact_context()

    async def process_frame(self, frame: Frame, direction: FrameDirection):
        await super().process_frame(frame, direction)
        # BotrixAI compaction: Gemini usually ends its turn before the buffered
        # audio finishes, so a due compaction also runs once playback stops
        # (after the shared mixin has released any deferred node transition, so
        # the reconnect never drops one).
        if (
            isinstance(frame, BotStoppedSpeakingFrame)
            and not frame.interrupted
            and not self._bot_is_responding
        ):
            await self._maybe_compact_context()

    async def _run_pending_node_transition_function_calls(self):
        await self._workflow_tool_deferral.release()

    async def _disconnect_for_reconnect(self) -> bool:
        """Disconnect without discarding a pending graceful shutdown.

        Returns:
            ``True`` when the caller should open a new Gemini session.
            ``False`` when a deferred :class:`EndFrame` was released instead.
        """
        await self._disconnect(preserve_pending_end_frame=True)
        if not self._end_frame_pending_bot_turn_finished:
            return True

        logger.info(
            "Releasing deferred EndFrame instead of reconnecting Gemini service"
        )
        await self._release_deferred_end_frame()
        return False

    async def _reconnect_for_node_transition(self) -> None:
        """Start a fresh connection and wait to seed the completed context.

        Gemini can report ``resumable=False`` while generating or executing a
        function call. A workflow transition happens at exactly that boundary,
        so using the last (older) resumption handle can omit the triggering user
        turn. Use the local LLMContext as the source of truth for this intentional
        handoff instead.
        """
        self._awaiting_node_transition_context = True
        self._node_transition_context_received = False
        self._node_transition_context_seed_started = False
        self._session_resumption_handle = None
        outgoing_task = self._connection_task
        should_open_new_session = await self._disconnect_for_reconnect()
        if not should_open_new_session:
            # The helper released a deferred EndFrame, so graceful shutdown now
            # owns the lifecycle and this node transition must not reconnect.
            self._awaiting_node_transition_context = False
            self._node_transition_context_received = False
            self._node_transition_context_seed_started = False
            return
        await self._await_outgoing_connection_stopped(outgoing_task)
        await self._connect(session_resumption_handle=None)

    async def _reconnect(self) -> None:
        """Resume once; if Google refuses the resume, reconnect fresh.

        Upstream retries the same resumption handle on every attempt. After
        Google drops a session (1011), gemini-3.8-live can refuse every resume
        of it with 1011 for minutes while its server still holds the dead
        connection (google-gemini/gemini-live-api-examples#60), so all three
        attempts failed and the call ended (run 667). The second attempt now
        starts a fresh session and reseeds it from LLMContext through the
        compaction-refresh path, which also holds the caller's audio meanwhile.
        """
        # Marks a transient reconnect, so a session that comes back without a
        # resumption handle re-seeds history (upstream's recovery path).
        self._reconnecting_after_error = True
        if self._session_resumption_handle and self._consecutive_failures >= 2:
            logger.warning(
                f"{self}: resuming the Gemini Live session was refused; "
                "reconnecting fresh and reseeding the conversation"
            )
            self._session_resumption_handle = None
            self._awaiting_context_compaction_seed = True
        await super()._reconnect()

    # ------------------------------------------------------------------
    # Superseded connections must not trigger reconnects (run-442)
    # ------------------------------------------------------------------
    #
    # Upstream's _disconnect() cancels the outgoing connection's loop with a
    # best-effort ~1s timeout and moves on whether or not it stopped. A loop
    # that survives then fails on its next read — self._session is already
    # cleared or belongs to the newer connection ("'NoneType' object has no
    # attribute 'receive'") — and upstream treats that as a real failure: it
    # counts it, reconnects on top of the newer connection, and after three
    # rounds ends the call with "Gemini Live connection failed after 3
    # consecutive attempts". These three overrides stop that without touching
    # upstream code: every error upstream reacts to goes through
    # _handle_connection_error, which now ignores errors from a loop that a
    # newer connection has replaced.

    async def _disconnect(self, *args, **kwargs):
        # First, before any await inside upstream's teardown can hand control
        # back to the outgoing loop. Arguments pass through: newer pipecat
        # takes _disconnect(preserve_pending_end_frame=...).
        self._connection_epoch += 1
        return await super()._disconnect(*args, **kwargs)

    async def _connection_task_handler(self, config):
        # Runs inside the connection's own task, so this binding is private to
        # this connection's loop.
        _LOOP_CONNECTION_EPOCH.set(self._connection_epoch)
        return await super()._connection_task_handler(config=config)

    async def _handle_connection_error(self, error: Exception) -> bool:
        started_under = _LOOP_CONNECTION_EPOCH.get()
        if started_under is not None and started_under != self._connection_epoch:
            logger.info(
                f"{self}: ignoring error from a superseded Gemini Live connection: {error}"
            )
            return False  # upstream then lets the old loop exit; no retry, no count
        return await super()._handle_connection_error(error)

    async def _await_outgoing_connection_stopped(
        self, task: asyncio.Task | None, *, timeout: float = 3.0
    ) -> None:
        """Make sure a connection being replaced has actually stopped before we
        start the next one.

        ``_disconnect()`` (upstream) cancels the outgoing connection's background
        loop with only a best-effort ~1s timeout, and proceeds regardless of
        whether that succeeded. If the loop is still alive when a new connection
        starts, it can still be mid-iteration reading ``self._session`` right as
        this method reassigns it — the connection-epoch guard (see
        ``_handle_connection_error``) makes that harmless if it still happens, but
        giving the outgoing loop a real chance to finish first means it usually
        doesn't happen at all, avoiding the wasted reconnect-and-discard cycle.

        Bounded rather than unconditional: a connection that never stops must
        not block reconnection forever, which would turn a freeze into a
        permanent one.
        """
        if task is None or task.done():
            return
        try:
            await asyncio.wait_for(asyncio.shield(task), timeout=timeout)
        except (TimeoutError, asyncio.CancelledError):
            logger.warning(
                f"{self}: outgoing Gemini Live connection did not stop in time"
            )
        except Exception:
            # Whatever it failed with is the outgoing connection's own concern —
            # already routed through its own error handling before we got here.
            pass

    # ------------------------------------------------------------------
    # Cost compaction: trade a reconnect for a cheaper context
    # ------------------------------------------------------------------

    @property
    def _context_compaction_enabled(self) -> bool:
        # A Gemini 2.5 reseed forces a recap utterance (see upstream
        # _create_initial_response), which is too intrusive to pay mid-call for a
        # cost win. On 3.x the reseed is silent, so compaction is free of UX cost.
        return CONTEXT_COMPACTION_TRIGGER_TOKENS > 0 and self._is_gemini_3

    async def _handle_msg_usage_metadata(self, message: LiveServerMessage):
        """Watch reported prompt size and flag compaction once it crosses the trigger."""
        await super()._handle_msg_usage_metadata(message)

        if not self._context_compaction_enabled or self._context_compaction_pending:
            return

        if self._awaiting_context_compaction_seed:
            # Gemini reports the finished turn's usage a moment after we start the
            # refresh, so this figure describes the context we are already
            # discarding. Acting on it would queue a second refresh against the
            # compacted session.
            return

        usage = message.usage_metadata
        prompt_tokens = (usage.prompt_token_count or 0) if usage else 0
        if prompt_tokens >= CONTEXT_COMPACTION_TRIGGER_TOKENS:
            logger.debug(
                f"{self}: context at {prompt_tokens} tokens, over the "
                f"{CONTEXT_COMPACTION_TRIGGER_TOKENS} compaction trigger; "
                "scheduling a session refresh"
            )
            self._context_compaction_pending = True

    def _node_transition_in_flight(self) -> bool:
        return bool(
            self._pending_node_transition_function_calls
            or self._awaiting_node_transition_context
            or (
                self._transition_function_call_task
                and not self._transition_function_call_task.done()
            )
        )

    async def _maybe_compact_context(self) -> None:
        """Refresh the session if it is over budget and this is a safe moment."""
        if not self._context_compaction_pending:
            return

        if self._node_transition_in_flight():
            # A transition already reconnects and reseeds from text, which is the
            # same compaction; let it do the work.
            self._context_compaction_pending = False
            return

        if self._user_is_speaking:
            # Stay connected through the utterance and retry after the next turn.
            return

        if not self._session or self._disconnecting or self._context is None:
            return

        self._context_compaction_pending = False
        await self._compact_context_via_reconnect()

    async def _compact_context_via_reconnect(self) -> None:
        """Reconnect and reseed from LLMContext, dropping accumulated audio.

        The live session keeps spoken history as audio; LLMContext keeps it as
        transcripts. Seeding a fresh session from LLMContext therefore replaces
        the accumulated audio with its much smaller, much cheaper text form, and
        every later turn is billed against that.
        """
        logger.info(f"{self}: compacting Gemini Live context via session refresh")
        self._awaiting_context_compaction_seed = True
        self._session_resumption_handle = None
        outgoing_task = self._connection_task
        if not await self._disconnect_for_reconnect():
            # The call is ending: a deferred EndFrame was released instead, so
            # graceful shutdown owns the lifecycle and no new session opens.
            self._awaiting_context_compaction_seed = False
            return
        await self._await_outgoing_connection_stopped(outgoing_task)
        await self._connect(session_resumption_handle=None)

    # ------------------------------------------------------------------
    # Frame handling: mute, TTSSpeakFrame, BotStoppedSpeakingFrame flush
    # ------------------------------------------------------------------

    def _can_release_workflow_tools_at_playback_stop(self) -> bool:
        # IN_PROGRESS can resume speaking after an audio gap.
        return self._turn_complete_pending_idle is None

    async def _send_user_audio(self, frame):
        # Muting is handled by RealtimeConversationMixin (silence, so Gemini's
        # input clock keeps running); this only holds audio across a
        # compaction reconnect.
        if self._awaiting_context_compaction_seed:
            # The session is down, so there is no input clock to keep fed:
            # muted audio is dropped rather than held and replayed later.
            if not self._user_is_muted:
                self._hold_audio_during_compaction(frame)
            return
        await super()._send_user_audio(frame)

    def _hold_audio_during_compaction(self, frame) -> None:
        """Retain user audio while the compaction reconnect is in flight.

        Upstream drops audio whenever the session is down, which would cost the
        user the first word of a reply that happened to land on the refresh.
        Holding it turns that into a short delay instead.
        """
        self._compaction_audio_frames.append(frame)
        self._compaction_audio_bytes += len(frame.audio)

        if self._compaction_audio_bytes <= MAX_COMPACTION_BUFFERED_AUDIO_BYTES:
            return

        logger.warning(
            f"{self}: compaction reconnect still in flight after "
            f"{MAX_COMPACTION_BUFFERED_AUDIO_BYTES} bytes of held audio; "
            "dropping the oldest"
        )
        while (
            self._compaction_audio_bytes > MAX_COMPACTION_BUFFERED_AUDIO_BYTES
            and self._compaction_audio_frames
        ):
            dropped = self._compaction_audio_frames.pop(0)
            self._compaction_audio_bytes -= len(dropped.audio)

    async def _flush_compaction_audio(self) -> None:
        """Replay audio held during the refresh into the fresh session."""
        if not self._compaction_audio_frames:
            return

        frames = self._compaction_audio_frames
        self._compaction_audio_frames = []
        self._compaction_audio_bytes = 0
        logger.debug(
            f"{self}: replaying {len(frames)} user audio frame(s) held during compaction"
        )
        for frame in frames:
            await super()._send_user_audio(frame)

    def _discard_compaction_audio(self) -> None:
        self._compaction_audio_frames = []
        self._compaction_audio_bytes = 0

    # ------------------------------------------------------------------
    # Context lifecycle: Dograh pre-populates self._context via the engine,
    # so upstream's "first arrival === self._context is None" check doesn't
    # work. We gate on _handled_initial_context instead and skip the
    # init-instruction reconciliation (Dograh updates system_instruction at
    # runtime via _update_settings, not via init).
    # ------------------------------------------------------------------

    @opening_request
    async def _handle_context(
        self,
        context: LLMContext | None,
        direction: FrameDirection = FrameDirection.DOWNSTREAM,
    ):
        if context is None:
            logger.warning(f"{self}: received context trigger before context was set")
            return
        if self._awaiting_node_transition_context:
            self._context = context
            self._node_transition_context_received = True
            await self._maybe_seed_node_transition_context()
            return
        if not self._handled_initial_context:
            self._handled_initial_context = True
            self._context = context
            await self._prepare_context_for_fresh_session()
            await self._create_initial_response()
        else:
            self._context = context
            await self._process_completed_function_calls(send_new_results=True)
            if direction == FrameDirection.UPSTREAM and self._content_awaiting_response:
                await self._complete_turn()

    async def _prepare_context_for_fresh_session(self) -> None:
        """Account for tool results that will be represented in a history seed.

        Gemini Live converts historical tool calls and results to text before
        sending them through ``send_client_content``. A fresh session therefore
        must not also receive those old call IDs through ``send_tool_response``:
        unlike a resumed session, it never issued those calls. Mark the results
        represented by the seed as complete and discard any queued live replies.
        """
        if self._context is not None:
            await self._process_completed_function_calls(send_new_results=False)
        self._pending_tool_results.clear()

    async def _handle_initial_greeting(
        self, context: LLMContext | None, greeting_text: str
    ):
        """Trigger the first Gemini turn with an exact static text greeting."""
        if context is None:
            logger.warning(
                f"{self}: received initial greeting trigger before context was set"
            )
            return

        self._handled_initial_context = True
        self._context = context
        await self._create_initial_greeting_response(greeting_text)

    async def _open_after_prerecorded_greeting(self, transcript: str | None):
        """Seed the greeting the caller heard and open the input gate.

        Gemini Live drops every caller audio frame until an opening turn has
        set ``_ready_for_realtime_input``, so a recording played straight to
        the transport leaves the session deaf as well as unseeded.
        """
        await self._prepare_context_for_fresh_session()
        await self._create_prerecorded_greeting_response(transcript)

    @opening_request
    async def _create_prerecorded_greeting_response(self, transcript: str | None):
        """Seed the spoken greeting, leaving the turn open for the caller.

        ``turn_complete=False`` is what separates this from every other
        opening: Gemini takes the history but is not asked to produce a turn,
        so it waits for the caller instead of greeting them again.
        """
        if self._disconnecting:
            return

        if not self._session:
            self._pending_prerecorded_greeting = (transcript,)
            self._run_llm_when_session_ready = True
            return

        self._pending_prerecorded_greeting = None

        adapter = self.get_llm_adapter()
        turns = cast(
            "list[Content | ContentDict]",
            list(
                (await adapter.get_llm_invocation_params(self._context)).get(
                    "messages", []
                )
            ),
        )
        if transcript:
            turns.append(Content(role="model", parts=[Part(text=transcript)]))
        if not self._is_gemini_3 and (
            not turns or getattr(turns[-1], "role", None) != "user"
        ):
            # Gemini 2.5 requires a seed to end on a user turn. Padding one
            # that already does would put two user turns back to back, which
            # happens with an untranscribed recording on a context the caller
            # has already spoken into.
            turns.append(Content(role="user", parts=[Part(text=" ")]))

        logger.debug("Seeding Gemini Live with a prerecorded greeting")

        try:
            if turns:
                await self._session.send_client_content(
                    turns=turns, turn_complete=False
                )
        except Exception as e:
            await self._handle_send_error(e)

        if not self._is_gemini_3:
            # 2.5 only picks seeded history up once a turn completes; let the
            # caller's first utterance carry that completion.
            self._needs_initial_turn_complete_message = True

        self._ready_for_realtime_input = True

    @opening_request
    async def _create_initial_greeting_response(self, greeting_text: str):
        """Ask Gemini Live to speak the configured greeting exactly once."""
        if self._disconnecting:
            return

        if not self._session:
            self._pending_initial_greeting_text = greeting_text
            self._run_llm_when_session_ready = True
            return

        self._pending_initial_greeting_text = None
        prompt = format_static_greeting_prompt(greeting_text)
        turn = Content(role="user", parts=[Part(text=prompt)])

        logger.debug("Creating Gemini Live initial response from static greeting")

        await self.start_ttfb_metrics()

        try:
            await self._session.send_client_content(
                turns=[turn],
                turn_complete=True,
            )
            # Gemini 3.x also needs a realtime-input nudge to begin inference.
            if self._is_gemini_3:
                await self._session.send_realtime_input(text=" ")
        except Exception as e:
            await self._handle_send_error(e)

        self._ready_for_realtime_input = True

    # ------------------------------------------------------------------
    # Session lifecycle: suppress upstream's automatic initial-context seed,
    # because Dograh's TTSSpeakFrame is the explicit first-turn trigger. Keep
    # upstream's no-handle reconnect seed so transient failures retain history;
    # intentional node transitions still wait for their updated context frame.
    # ------------------------------------------------------------------

    @traced_gemini_live(operation="llm_setup")
    async def _handle_session_ready(self, session):
        logger.debug(
            f"In _handle_session_ready self._run_llm_when_session_ready: {self._run_llm_when_session_ready}"
        )
        self._session = session
        if self._awaiting_node_transition_context:
            # Do not accept realtime input until the function-call result frame
            # has updated the shared context and that complete history is seeded.
            self._ready_for_realtime_input = False
            await self._maybe_seed_node_transition_context()
            return

        reconnecting_after_error = self._reconnecting_after_error
        self._reconnecting_after_error = False
        if self._awaiting_context_compaction_seed:
            # Compaction refresh, or a fresh session after Google refused a
            # resume: the context is already complete, so seed it straight away.
            # for_reconnect keeps the seed silent on Gemini 3.x. The fresh
            # session never issued the tool calls in this history, so they are
            # represented in the seed rather than re-sent as tool responses.
            self._awaiting_context_compaction_seed = False
            self._ready_for_realtime_input = True
            await self._prepare_context_for_fresh_session()
            await self._create_initial_response(for_reconnect=True)
            await self._flush_compaction_audio()
            await self._drain_pending_tool_results()
            return
        if self._run_llm_when_session_ready:
            # Context arrived before session was ready — fulfil the queued
            # initial response now.
            self._run_llm_when_session_ready = False
            if self._pending_prerecorded_greeting is not None:
                # This is a brand-new session, so no queued result can refer to
                # a function call issued by it.
                self._pending_tool_results.clear()
                (transcript,) = self._pending_prerecorded_greeting
                await self._create_prerecorded_greeting_response(transcript)
            elif self._pending_initial_greeting_text is not None:
                self._pending_tool_results.clear()
                await self._create_initial_greeting_response(
                    self._pending_initial_greeting_text
                )
            else:
                await self._prepare_context_for_fresh_session()
                await self._create_initial_response()
        elif self._session_resumption_handle:
            # The provider restores the session; pending tool results can now
            # be replayed without re-sending local history.
            self._ready_for_realtime_input = True
            await self._drain_pending_tool_results()
        elif reconnecting_after_error and self._context:
            # Pipecat 1.8.1 added this recovery for failures that happen before
            # Gemini sends a resumption handle. Represent completed tool calls
            # in the history seed; the fresh session must not receive their old
            # IDs again through the live tool-response channel.
            await self._prepare_context_for_fresh_session()
            await self._create_initial_response(for_reconnect=True)
        # Otherwise this is Dograh's initial, pre-populated connection. Wait
        # for its TTSSpeakFrame/context trigger instead of auto-generating.

    async def _maybe_seed_node_transition_context(self) -> None:
        if (
            not self._awaiting_node_transition_context
            or not self._node_transition_context_received
            or not self._session
            # A node-transition context frame can arrive while the reconnect's
            # disconnect is still in flight: _session still points to the old
            # session being torn down, so `not self._session` above does not yet
            # protect us. Seeding here would run against the dying session and
            # clear the node-transition flags, so the real seed never happens
            # when the fresh session is ready, and every word the caller says
            # after the transition is dropped. Wait until the reconnect settles.
            # (Upstream dograh fa1df112; seen here on run 600.)
            or self._disconnecting
            or self._node_transition_context_seed_started
        ):
            return

        self._node_transition_context_seed_started = True
        try:
            await self._prepare_context_for_fresh_session()
            await self._create_initial_response()
            self._awaiting_node_transition_context = False
            self._node_transition_context_received = False
        finally:
            self._node_transition_context_seed_started = False
