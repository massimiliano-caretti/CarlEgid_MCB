"""
Handling of one chat turn with CarlEgid (the orchestrator).

One turn:
  1. saves the user message (with attachments) or prepares the regeneration
  2. recalls the relevant long-term memories and updates the short-term
     summary if the chat is long
  3. runs the agentic loop in a separate task, forwarding the events
     to the interface via Server-Sent Events
  4. at the end of the turn: automatic title (first answer) and consolidation
     of the long-term memory in the background

The turn can be stopped by the user (Stop button).

Multi-user: at most server.max_parallel_turns answers are processed
together (the others wait in a queue, with a status message); the users
connected from the network have at most server.max_turns_per_user concurrent
answers and work with restrictions (see auth/access_policy.py).

The parts of the runner live in engine/agents/chat/ (request, streaming, preparation, turn context,
verification, post-turn work) as mixins of ChatRunner; the turn itself (_run_turn) runs the phases of
engine/agents/chat/turn_phases/ in order; this module re-exports every public name (callers and tests import
from here).
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections import OrderedDict, deque
from typing import TYPE_CHECKING

from engine.agents.chat.post_turn import PostTurnMixin
from engine.agents.chat.turn_phases import cleanup, context, finalize, loop_run, prepare, tools
from engine.agents.chat.turn_phases.state import TurnState
from engine.agents.chat.preparation import TurnPreparationMixin
from engine.agents.chat.streaming import TurnStreamingMixin
from engine.agents.chat.turn_context import TurnContextMixin
from engine.agents.chat.verification import TurnVerificationMixin
from engine.agents.prompts.prompt_snapshot import PromptSnapshots
from engine.agents.prompts.prompt_state import PromptStateStore
from engine.agents.runs.turn_broadcast import TurnBroadcast
from engine.agents.runs.turn_journal import TurnJournal
from engine.core.background_tasks import run_to_end
from engine.core.perf import IDLE_HEAP, PHASES
from engine.core.platform import net_attempts, net_block
from engine.storage import temporary_chat
from engine.storage.conversation_store import turn_snapshot
from engine.tools.framework.tool_variants import sync_tool_variants
from engine.agents.runs import task_store as runs
from engine.core.ids import utc_now_iso

# Public names of the parts (engine/agents/chat/), importable from here as before the split
from engine.agents.chat.post_turn import _log_background_failure  # noqa: F401
from engine.agents.chat.request import ChatAccessError, ChatTurnRequest, frozen_index  # noqa: F401
from engine.agents.chat.turn_context import DOCUMENT_RELEVANCE_THRESHOLD  # noqa: F401

if TYPE_CHECKING:
    from engine.core.service_views import ChatTurns

logger = logging.getLogger(__name__)

RECENT_TURNS = 20                                       # finished turns whose speeds stay in memory (the monitor)


class ChatRunner(TurnStreamingMixin, TurnPreparationMixin, TurnContextMixin, TurnVerificationMixin, PostTurnMixin):
    def __init__(self, services: "ChatTurns"):
        self._services = services
        self._reply_tokens: OrderedDict[str, int] = OrderedDict()   # chat -> expected output of its last turn
        self._active: dict[str, asyncio.Task] = {}
        self._inboxes: dict[str, list[dict]] = {}      # messages written while the agent works (to be delivered)
        self._interjections_closed: set[str] = set()   # chats whose loop has finished (interject: send normally)
        self._turn_updates: dict[str, list[str]] = {}  # all the messages of the turn (read by the specialists)
        self._background: set[asyncio.Task] = set()
        self._turn_users: dict[str, str | None] = {}   # chat -> user of the turn in progress
        self._broadcasts: dict[str, TurnBroadcast] = {}  # chat -> broadcast of the turn in progress (to reconnect)
        self._turn_slots = asyncio.Semaphore(max(1, services.settings.server.max_parallel_turns))
        self._slot_waiting: set[str] = set()            # chats whose turn waits for a free turn slot
        self._turn_models: dict[str, str] = {}          # chat -> model of the turn in progress (side questions)
        self.recent_turns: deque[dict] = deque(maxlen=RECENT_TURNS)   # the last turns' speeds (carlegid monitor)
        # D85: stable system prompt per chat and model; it and the window decisions survive a restart (prompt_state.py)
        self._prompt_state = PromptStateStore(services.settings.paths.data_dir)
        self._prompt_snapshots = PromptSnapshots(store=self._prompt_state)
        if hasattr(services.context_builder, "window_state"):
            services.context_builder.window_store = self._prompt_state
        from engine.agents.tool_choice import tool_list_state      # a chat's tool list survives a restart too
        selector = getattr(services, "tool_selector", None)
        if selector is not None and hasattr(selector, "state_store") and tool_list_state.enabled(services.settings):
            selector.state_store = self._prompt_state
        # Several chats open at once: who is open, messages between chats, side questions (engine/agents/chat/chat_links.py)
        from engine.agents.chat.chat_links import ChatLinks
        services.chat_links = self.links = ChatLinks(services, self)
        # Finished background tasks wake their idle chat; a chat that needs the person tells them (T17, T20)
        from engine.agents.chat.attention import AttentionNotifier
        from engine.agents.chat.background_wake import BackgroundWake
        services.background_wake = self.background_wake = BackgroundWake(services, self)
        services.attention = self.attention = AttentionNotifier(services)
        from engine.agents.away.desk import restore as restore_away
        restore_away(services)                           # SG-9: chats left away before a restart (no file: nothing read)
        from engine.agents.delegation.background import BackgroundAgents
        services.background_agents = self.background_agents = BackgroundAgents(services)   # T21
        from engine.tools.personal.chats import register_chat_tools
        register_chat_tools(services)                    # only with server.chat_messaging_tools on
        from engine.tools.personal.photo_memory import register_photo_memory_tools
        register_photo_memory_tools(services)            # only with memory.photo_memories on
        from engine.tools.personal.investigation import register_investigation_tool
        register_investigation_tool(services)            # only with agent.investigation on
        from engine.tools.personal.mod_create import register_mod_tool
        register_mod_tool(services)                      # only with interface.mods on (RG-9)
        if getattr(getattr(services.settings, "scene3d", None), "enabled", False) is True:   # off: not even imported
            from engine.tools.media.scene3d import register_scene3d_tool
            register_scene3d_tool(services)              # create_3d_scene (docs/SCENE3D.md)
            from engine.tools.media.assets3d import register_asset_tools
            register_asset_tools(services)               # find_3d_asset / fetch_3d_asset (assets3d.enabled)
        if getattr(getattr(services.settings, "games", None), "godot_bridge", False) is True:   # off: not even imported
            from engine.tools.code.game_playtest import register_game_tool
            register_game_tool(services)                 # game_playtest (docs/GAME_BRIDGE.md)
        if getattr(getattr(services.settings, "llm_wiki", None), "enabled", False) is True:   # off: not even imported
            from engine.assistant.llm_wiki.register import register_llm_wiki_tools
            register_llm_wiki_tools(services)            # the LLM Wiki's four tools (LW1)
        from engine.tools.code.harness_delegation import register_harness_tool
        register_harness_tool(services)                  # only with coding_harnesses.enabled on
        from engine.tools.orchestration.external_chats import register_bridge_tools
        register_bridge_tools(services)                  # only with agent_bridge.enabled on (Claude / Codex chats)
        sync_tool_variants(services)                     # run_python edits / read_file paths (agent settings)
        # Crash-safe resume: durable journal of the running turns (engine/agents/runs/turn_journal.py)
        self.journal = TurnJournal(services.database)
        services.turn_journal = self.journal
        # Durable task state of every turn and the data of its Run page (engine/agents/runs/task_store/)
        self.task_store = runs.TaskStore(services.database)
        services.task_store = self.journal.task_store = self.task_store
        if hasattr(getattr(services, "checkpoints", None), "revert_observers"):
            # Undone turns: "reverted" label + their model's success amended (agents/trajectory_labels.py)
            from engine.agents.runs.trajectory_labels import on_reverted
            services.checkpoints.revert_observers.append(
                lambda chat, undone: on_reverted(services, self.task_store, chat, undone))
        self._shutting_down = False
        # Turn tasks that ended interrupted (Stop / shutdown): _run_turn catches the cancellation, so task.cancelled()
        # is False for them; no "Answer ready" notification for these
        self._interrupted_turns: set[asyncio.Task] = set()

    def _note_frontier(self, conversation_id: str, model_name: str) -> float:
        """Turn-note frontier of the chat's window (it moves when a compaction drops old turn notes); 0 if unknown."""
        builder = getattr(self._services, "context_builder", None)
        try:
            return float(builder.window_state(conversation_id, model_name).note_frontier) \
                if hasattr(builder, "window_state") else 0.0
        except Exception:
            return 0.0

    def _window_cut(self, conversation_id: str, model_name: str) -> float:
        """The first message of the chat's window: it moves at a cut only."""
        builder = getattr(self._services, "context_builder", None)
        try:
            return float(builder.window_state(conversation_id, model_name).cut_seq) \
                if hasattr(builder, "window_state") else 0.0
        except Exception:
            return 0.0

    def _keep_window(self, conversation_id: str, model_name: str) -> None:
        """End of a turn: the window decisions outlive the process, like the snapshot (prompt_state.py)."""
        builder = getattr(self._services, "context_builder", None)
        if hasattr(builder, "window_state") and getattr(self._services.settings.agent, "stable_prompt_per_chat", True):
            self._prompt_state.save_window(conversation_id, model_name, builder.window_state(conversation_id, model_name))

    # ------------------------------------------------------------------ #
    # Turn execution
    # ------------------------------------------------------------------ #

    async def _run_turn(self, request: ChatTurnRequest, conversation: dict, emit) -> None:
        """
        One turn, phase by phase (engine/agents/chat/turn_phases/): prepare, tool selection, context and prompt,
        the loop run, finalize; the cleanup always runs. The phases share one TurnState. A temporary chat's turn runs
        in its scope (engine/storage/temporary_chat): what it makes stays in its TEMPORARY_CHAT folder, nothing is kept.
        """
        layout = temporary_chat.layout_of(conversation["id"]) if conversation.get("temporary") else None
        with temporary_chat.turn(layout), IDLE_HEAP.turn():     # the full collection waits for the end (PERF-14)
            await self._run_phases(request, conversation, emit)

    async def _run_phases(self, request: ChatTurnRequest, conversation: dict, emit) -> None:
        net_block.act_for(request.user_id)                  # the WEB button: this turn is its user's work (his block)
        net_attempts.set_turn(conversation["id"], request.model or conversation.get("model") or "")   # what it stops says
        turn = TurnState(services=self._services, request=request, conversation=conversation, emit=emit,
                         conversation_id=conversation["id"], residency=getattr(self._services, "residency", None),
                         started_at=utc_now_iso(), started_clock=time.monotonic())
        timed = PHASES.timed                                 # the phases' durations (engine/core/perf; measuring only)
        # The turn's read-only message snapshot: its readers share one read of the chat (I217 M1 d, turn_snapshot.py)
        turn.messages, snapshot_token = turn_snapshot.begin(self._services.conversations, turn.conversation_id)
        try:
            with timed("turn.prepare"):
                if not await prepare.prepare(self, turn):
                    return
            with timed("turn.select_tools"):
                await tools.select_tools(self, turn)
            with timed("turn.gather_context"):
                await context.gather_context(self, turn)
            with timed("turn.plan_prompt"):
                await context.plan_prompt(self, turn)
            with timed("turn.run_loop"):
                await loop_run.run_loop(self, turn)
            with timed("turn.finalize"):
                await finalize.finalize(self, turn)
        except asyncio.CancelledError:
            await cleanup.interrupted(self, turn)
        except Exception as exc:
            await cleanup.failed(turn, exc)
        finally:
            with timed("turn.cleanup"):
                await run_to_end(cleanup.cleanup(self, turn))     # a Stop now never cuts it (the slot is released)
            turn_snapshot.end(snapshot_token)
            PHASES.add("turn.total", time.monotonic() - turn.started_clock)
            if turn.telemetry is not None:                   # the turn's OpenTelemetry trace (telemetry.enabled)
                turn.telemetry.finish(turn.run_status, time.monotonic() - turn.started_clock)
