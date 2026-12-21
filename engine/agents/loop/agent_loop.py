"""
Agentic loop: LLM <-> tools.

At every step:
  1. rebuilds the system prompt and the context
  2. queries the model (streaming if the agent talks to the user)
  3. saves the assistant message with any tool calls
  4. for every call: asks for permission if needed, runs it, registers the
     produced files as attachments of the chat, saves the result
  5. if there are no calls the answer is final; otherwise it repeats

The same loop serves both the orchestrator (persistent transcript, text streamed to the interface) and the
specialists (ephemeral transcript, only the tool events reach the user).
"""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from typing import TYPE_CHECKING, Any

from engine.agents.runs import activity, agent_runs
from engine.agents.loop import adaptive_thinking, args_only_calls, file_answer
from engine.agents.strategy.attempts import AttemptsLog
from engine.agents.loop.common import (  # noqa: F401  (re-exported: the public import path of these names)
    ANALYSIS_REQUEST, ANALYSIS_TITLE, BEFORE_FINISH_FAILED_NOTE, BEFORE_FINISH_RETRIES, CHANGE_STRATEGY_HINT,
    COMMAND_SNAPSHOT_TOOLS, CONTEXT_STEP, EDITING_TOOLS, LESSON_TOOLS, MALFORMED_CALL_NOTE, MAX_REPETITION_RETRIES,
    NO_PROGRESS_WARNING, PARALLEL_EXCLUDED_TOOLS, REFLECTION_NOTE, REFLECTION_THRESHOLD, REPEATED_CALL_NOTE,
    REPEATED_FAILURE_THRESHOLD, SENTENCE_ENDINGS, STUCK_NOTICE, TEXT_TOOLS_NOTE, TOOL_CALL_FAILED_TEXT,
    empty_nudge, TOOL_CALL_PARSE_ERROR, TRUNCATED_CALL_NOTE, TRUNCATION_NUDGE, WORKING_ROOM_TOKENS, AgentConfig, ModelTurn,
    SafePointHook, SystemPromptBuilder, analysis_note, analysis_worthwhile, describe_tools_as_text,
    is_tool_call_parse_error, looks_truncated, required_context, truncation_nudge_due,
)
from engine.agents.loop.model_call import ModelCallMixin
from engine.agents.loop.progress import ProgressMixin
from engine.agents.loop.prompting import PromptMixin
from engine.agents.loop.recall import RecallMixin
from engine.agents.loop.recitation import RecitationMixin
from engine.agents.loop.robustness import RobustnessMixin
from engine.agents.loop.thinking import ThinkingMixin
from engine.agents.loop.tools import ToolExecutionMixin
from engine.agents.loop import chat_budget, live_pages
from engine.agents.loop.turn_notices import TurnNoticesMixin
from engine.agents.runs.transcripts import Transcript
from engine.coding.remote import tools as remote_tools
from engine.coding.workspace.checkpoints import BestStateTracker
from engine.coding.turn.lessons import PendingError
from engine.core import log_context, stream_events
from engine.core.ids import new_id
from engine.llm.context.context_builder import estimate_tokens
from engine.tools.framework.base import Tool, ToolContext, ToolResult

if TYPE_CHECKING:
    from engine.core.service_views import TurnServices

logger = logging.getLogger(__name__)


class AgentLoop(PromptMixin, ThinkingMixin, ProgressMixin, RecallMixin, ModelCallMixin, RobustnessMixin,
                ToolExecutionMixin, RecitationMixin, TurnNoticesMixin):
    """
    The agentic loop of one turn. The main loop and the state of the turn are here; the other concerns are
    mixins in engine/agents/loop/ (see its __init__.py).
    """

    def __init__(
        self,
        services: "TurnServices",
        config: AgentConfig,
        transcript: Transcript,
        tool_context: ToolContext,
        build_system_prompt: SystemPromptBuilder,
        on_safe_point: SafePointHook | None = None,
    ):
        self._services = services
        self._config = config
        self._transcript = transcript
        self._ctx = tool_context
        self._build_system_prompt = build_system_prompt
        self._on_safe_point = on_safe_point
        self._tools = {tool.name: tool for tool in remote_tools.swapped(config.tools, tool_context)}   # remote chat
        self._ctx.active_tools = list(self._tools)
        self.produced_files: list[dict] = []
        self.produced_previews: list[dict] = []
        self.tool_outputs: list[str] = []         # results of the tools of this turn
        self._consecutive_failures: dict[str, int] = {}
        self._pending_notes: list[str] = []      # system notes for the next step (not saved in the chat)
        self._nudge_used = False
        self._empty_nudge_used = False                   # empty final answer (thinking only): one reminder
        self._echo_used = False                          # final answer copying the previous one: one rewrite
        self._previous_answer: str | None = None         # the chat's last visible answer before this turn
        self.echo_request = ""                           # the person's message (set by the chat runner)
        self._capability_noted = False                   # "I cannot X" with a tool for X (loop/capability_check.py)
        self._numbers_noted = False                      # a number about itself the turn never read (loop/self_numbers.py)
        self._date_noted = False                         # a weekday against the calendar (loop/date_check.py)
        self._date_fixed = ""                            # ... and that answer with the weekday corrected
        self._agent_claim_noted = False                  # an agent claimed but never called (loop/capability_check.py)
        # CarlEgid calls delegate_task itself (loop/harness_delegation.py): the call waiting to run, done once a turn
        self.harness_call: dict | None = None
        self._harness_delegated = False
        self._harness_first_seen = False                 # the model's first answer of the turn was looked at
        self.tool_log: list[tuple[str, bool]] = []   # (tool, succeeded) for the verifier
        self.edit_log_indexes: set[int] = set()      # tool_log positions of the calls that changed files
        self._answered_calls: set[str] = set()       # ids of the tool calls whose result is in the transcript
        self.successful_scripts: list[dict] = []     # successful run_python scripts (skill candidates)
        self.modified_files: list[Path] = []         # files changed by the edit tools (edits.py) in this turn
        self.last_test_ok: bool | None = None        # outcome of the last run_tests (None = never run)
        self.tests_after_last_edit = False           # run_tests executed after the last edit?
        self.recent_errors: list[str] = []           # latest tool errors (for the stuck report)
        self._analysis = ""                          # initial analysis (coding mode)
        self._turn_note = ""                         # context of the turn (time, memories, documents), fixed once
        self._stable_prompt: str | None = None       # system prompt of the turn, fixed at its first request
        self._call_failures = 0                      # steps whose malformed tool calls could not be recovered
        self._requirements_noted = False             # requirements checklist already sent as a step note
        self._window_started = False                 # first build of the window of this turn done?
        self._schema_cache: tuple | None = None      # (tool names, schemas, tokens): rebuilt only when the tools change
        self._seen_calls: set[str] = set()           # signatures of the calls already made (progress check)
        self._steps_without_progress = 0
        self._step_progress = False
        self._last_signature = ""
        self._end_turn_text = ""                     # text that closes the turn (ask_user)
        # The question that closed the run ({"text", "choices", "previews"}; None = none). forward_question: a
        # delegated run whose question the delegation tool hands to the main turn (its card is shown there, once)
        self.question: dict | None = None
        self.forward_question = False
        # A call the engine makes before the first model call of the turn (the user's answer to a delegated run that
        # asked a question, engine/agents/delegation/waiting.py): (call, coroutine factory -> ToolResult) or None
        self.opening_call: tuple[dict, Any] | None = None
        self.steps = 0                               # model calls made in this turn (usage statistics)
        self.prompt_tokens = 0                       # tokens read by the model (sum over the steps)
        self.output_tokens = 0                       # tokens written by the model
        self.eval_seconds = 0.0                      # time the model spent writing them (Ollama eval_duration): tokens/s
        self.closed_by_system = False                # the turn ended with a system message (question, stuck, step limit)
        self.external_steps = 0                      # steps of helper agents charged to this run (nested delegation)
        self.refunded_steps = 0                      # steps given back during the run (refund_step)
        self._pending_errors: dict[str, PendingError] = {}   # tool -> error not solved yet
        self.solved_errors: list[PendingError] = []          # errors solved in the turn (they become lessons)
        # Robustness: turn trace, context-full warning, truncated tool calls, mid-turn compaction
        self._trace = self._make_trace()
        self._context_warned = False
        self._last_request: tuple[list[dict], dict] | None = None   # (messages, options) of the last model call
        self._num_predict_boost = 0                  # raised output limit for the next call (once per turn)
        self._num_predict_boosted = False
        self._turn_reply_tokens: int | None = None   # expected output of a call of this turn (reply reserve)
        self.compactions = 0                         # task-state summaries written in this turn
        self.restarts = 0                            # fresh restarts from a task summary (agents/fresh_restart.py)
        self._edits_done = 0                         # successful edits of the turn (project hooks)
        self._hook_notes: dict[str, str] = {}        # call id -> note of before_tool hooks that did not run
        self._edits_checked = 0                      # edits already covered by the before_finish hooks
        self._before_finish_retries = 0
        self.hook_reports: list[str] = []            # reports of the before_finish hooks of the turn
        # Test intelligence of the turn (engine/coding/verification): None when not active
        # (only a main coding turn can have one: any other turn never imports the verification package, I217 M3)
        self.verification = self.verification_log = None
        if config.coding and config.stream_to_user:
            from engine.coding.verification.loop_hooks import create_session
            self.verification = self.verification_log = create_session(self)
        # Structured debugging protocol (agents/debug_mode.py): active only on bug tasks or after start_debugging
        from engine.agents.modes import debug_mode
        self.debug = None if config.lean else debug_mode.create_session(self)   # lean: no protocol notes
        # Task ledger of the chat (engine/agents/loop/task_ledger_hooks.py, agent.task_ledger) and the debugging board
        # (engine/agents/modes/debug_experiments.py, agent.debug_experiment_gate): None while off
        from engine.agents.loop import task_ledger_hooks
        self.task_ledger = task_ledger_hooks.create(self)
        self.debug_board = None
        # Requirements checklist of the turn (engine/agents/modes/requirements.py, set by prepare_requirements) and the
        # attempts log behind the strategy reset (engine/agents/strategy/attempts.py): coding mode only
        self.requirements = None
        self.attempts = AttemptsLog() if config.coding else None
        # The impasse rule of a work turn (engine/agents/loop/impasse_hooks.py, agent.impasse_rule): None while off
        from engine.agents.loop import impasse_hooks
        self.impasse = impasse_hooks.create(self)
        # Best state observed in the turn (engine/coding/workspace/checkpoints.py): a strategy reset branches from it
        self.best_states = BestStateTracker() if config.coding and getattr(
            services.settings.agent, "reset_restore_best", True) else None
        self.localization = None                         # fault localization of the turn (engine/coding/analysis/localization/)
        # Durable task state and Run page (engine/agents/runs/task_store/): set by the chat runner on the main loop
        self.task_recorder = None
        self.recovered_tool_calls = 0                  # invalid calls recovered by constrained_recovery.py
        self.constrained_recovery: bool | None = None  # the request's A/B choice (None = agent.constrained_recovery_models)
        self.invalid_tool_calls = 0                    # calls of the turn that could not be used (telemetry)
        self.unrecovered_tool_calls = 0                # invalid calls no usable call followed (route_outcomes.py)
        self.measured_weak = False                     # tool calls measured weak (model_card.py): every repair format
        self.domain_turn = None                        # scientific domain turn (domain_checks.py): scripts + checks
        self.architect_plan = None                     # architect -> editor of the turn (architect_editor.py, opt-in)
        self.expert = None                             # external expert calls of the turn (expert_call.py, opt-in)
        self.completed_actions: dict[str, dict] = {}     # side effects done before an interruption (resume)
        self.unknown_outcome_actions: dict[str, dict] = {}   # side effects RUNNING at the interruption (resume)
        self.check_crashes: list[dict] = []              # checks that crashed: "not verified" (review/evidence_port.py)
        self.stop_reason = ""                            # finished | question | stuck | strategy_stop | step_limit
        self._call_started: dict[str, float] = {}
        # Virtual context (engine/agents/virtual_context): archive of what left the window, recall at step boundaries
        self._recall_due = False
        self._recall_seen = 0                            # tool outputs already looked at by the automatic recall
        self._recall_notes = 0
        self._recall_started = False                     # the first recall of the turn also reads the request
        self._last_answer_text = ""
        self._recall_tool_decided = False
        self._hidden_tools: dict[str, Tool] = {}         # callable when named, not offered (their schema costs too much)
        # Adaptive thinking per step (engine/agents/loop/adaptive_thinking.py): decided before every main model call
        self._think_decision: adaptive_thinking.ThinkDecision | None = None
        self._think_log_mark = 0                         # tool_log entries already looked at by the decision
        self._think_resets_seen = 0
        self._think_quick_streak = 0
        self._think_prev_calls = True                    # the previous step asked for tools
        self.think_decisions: list[dict] = []            # per step: think flag and reason (trace, statistics)
        # Model-gap assists (engine/coding/assist): API cards, call sites, probes, hints... sized to the model
        from engine.coding.assist.loop_hooks import create_session as create_assist_session
        self.assist = None if config.lean else create_assist_session(self)
        # Print-only debug scripts (engine/coding/strategies/probe_scripts.py): nudge (agent.probe_nudge), cap (agent.probe_cap)
        from engine.coding.strategies import probe_scripts
        self.probes = probe_scripts.counter_for(services.settings, config.lean) if config.coding else None
        self._repetition_retries = 0                     # degenerate loops of the model resampled in this turn
        self._request_text = ""                          # request of the turn (set by prepare_requirements)
        self._recitation_interval: tuple[int, str] | None = None     # goal + plan recited every K steps (recitation.py)
        self._recitation_last_step = 0
        self._recaps_seen = 0
        self.recitations = 0
        self._wrap_up_noted = False                      # wrap-up note of this run of the loop (loop/turn_notices.py)
        self._wrap_up_time_noted = False                 # the time-budget note (independent of the step one)
        self._recitation_offset = 0                      # rotation of the open requirements in the recitation
        # Repetition guard across the steps of the turn (loop/narration_repeats.py, agent.repetition_guard)
        from engine.agents.loop import narration_repeats
        self.narration = narration_repeats.NarrationRepeats() if narration_repeats.enabled(services.settings) else None
        # Termination rules of coding turns (loop/finish_rules.py): a repeated "done" text with only harmless calls is
        # the final answer; test re-runs with nothing changed are not progress
        from engine.agents.loop import finish_rules
        agent_settings = getattr(services.settings, "agent", None)
        self.finish_rule = finish_rules.FinishRule() if config.coding and getattr(
            agent_settings, "finish_on_repeated_summary", False) is True else None
        self.test_reruns = finish_rules.TestReruns() if config.coding and getattr(
            agent_settings, "test_rerun_no_progress", False) is True else None
        self._parse_errors = 0                           # backend tool-call parse errors of the turn (loop/model_call.py)
        self._text_tools_turn = False                    # the rest of the turn runs with the tools described as text
        if config.stream_to_user:                        # a new turn: a previous turn's cached test run is never served
            from engine.tools.code.test_rerun_cache import forget
            forget(getattr(tool_context, "conversation_id", ""))

    # ------------------------------------------------------------------ #
    # Main loop
    # ------------------------------------------------------------------ #

    async def run(self) -> str:
        """Runs the loop until the final answer. Returns the final text."""
        # Live activity indicator of the turn (agents/activity.py); the main agent stores the message statistics
        activity.begin(getattr(self._services, "conversations", None) if self._config.stream_to_user else None)
        self._notify_safe_point_hook("loop_started")
        label = getattr(self._config, "agent_label", None)
        tokens = log_context.bind(agent=label) if label else []      # a sub-agent's lines carry its name ("a=")
        try:
            return await self._subagent_start_hooks() or await self._run_steps()   # a hook may end a sub-agent first
        except asyncio.CancelledError:
            file_answer.on_stop(self)                        # files made, no answer yet: a short one (agent.files_answer)
            raise
        except Exception as exc:
            self._trace.event("error", f"{type(exc).__name__}: {exc}")
            raise
        finally:
            self._notify_safe_point_hook("loop_finished")
            self._trace.flush()
            log_context.unbind(tokens)

    async def _withdraw_echo(self, turn, message_id: str) -> bool:
        """A final answer copying the previous answer or the person's message (loop/echo_guard.py): withdrawn, never
        saved, a note asks for a real answer (once per turn). First an earlier reply of THIS turn: single_reply.py."""
        from engine.agents.loop.echo_guard import ECHO_NOTE, echo_note, spared
        from engine.agents.loop.single_reply import replace_earlier
        await replace_earlier(self, turn)                # one message, one reply (agent.single_reply)
        note = "" if self._echo_used or spared(self) else await echo_note(
            turn.content, self._previous_answer or "", self.echo_request or self._request_text)
        if not note:
            return False
        self._echo_used, copied = True, "the previous one" if note == ECHO_NOTE else "the person's message"
        logger.info("Final answer repeats %s: withdrawn, asking for a new one", copied)
        self._trace.event("echo", f"final answer repeated {copied}: rewritten", problem=True)
        if self._config.stream_to_user:
            # the interfaces remove the streamed copy (clients that do not know the event ignore it)
            await self._ctx.emit(stream_events.StreamEvent("message_withdrawn", {"id": message_id}))
            await self._ctx.emit(stream_events.message_end({"id": message_id, "role": "assistant", "content": ""}))
        self.add_note(note)
        return True

    def _notify_safe_point_hook(self, name: str) -> None:
        """Tells the safe-point hook (when it wants to know) that a run of the loop starts or ends."""
        callback = getattr(self._on_safe_point, name, None)
        if callback is not None:
            try:
                callback()
            except Exception as exc:
                logger.warning("Safe-point hook %s failed: %s", name, exc)

    async def _run_steps(self) -> str:
        if self._previous_answer is None and self._config.stream_to_user:
            from engine.agents.loop.echo_guard import last_visible_answer
            self._previous_answer = last_visible_answer(self._services, getattr(self._ctx, "conversation_id", None))
        self._end_turn_text, self.question = "", None
        # A fix round / reminder runs the loop again: the flags describe how THIS run ended, not an earlier one
        self.closed_by_system, self.stop_reason = False, ""
        self._wrap_up_noted = self._wrap_up_time_noted = self._last_step_refunded = False
        if self.opening_call is not None and await self._run_opening_call():
            self.stop_reason = "question"
            return await self._finish_with(self._end_turn_text)       # asked again: wait for the user's answer
        if self.assist is not None:                      # a chat already handed to a bigger model starts on it
            from engine.coding.assist.carry_over import resume_escalation
            await resume_escalation(self)                # never raises: the turn goes on with the chosen model
        if self._needs_initial_analysis():
            await self._initial_analysis()
        for step in self._step_numbers():
            if self.external_steps and step + self.external_steps >= self._config.max_steps + self.refunded_steps:
                break                                        # helper agents used up the rest of this run's budget
            # Safe point: between one step and the next (never between a tool call and its result)
            await self._safe_point()
            if step == 0 and self.harness_call is None:
                from engine.domains.framework.agent_gate import open_turn
                await open_turn(self)                        # a certain agent (gate tier A, auto on): the first move
            if self.harness_call is not None:                # the model only talked about delegating: CarlEgid does it
                from engine.agents.loop.harness_delegation import run_call
                if await run_call(self):
                    self.stop_reason = "question"
                    return await self._finish_with(self._end_turn_text)   # the agent asked the user: wait
                await live_pages.read_due(self)
            self._turn_notices(step)                         # wrap-up note, exited background processes (off by default)
            parts = await self._prompt_parts()
            turn_note = self._turn_note_for(parts)
            self._recall_due = True                          # step boundary: automatic recall (virtual context)
            options, messages = await self._step_messages(parts, turn_note)
            for note in self._pending_notes:                 # transcripts that cannot keep notes: sent once
                messages.append({"role": "user", "content": note})
            self._pending_notes = []
            options = self._take_num_predict_boost(options)
            from engine.agents.loop import step_output_cap
            options = step_output_cap.apply(self, options)   # a real deadline: one step writes at most its share
            if self._config.stream_to_user:
                await self._ctx.emit(stream_events.StreamEvent("context_usage", {
                    "used": sum(map(estimate_tokens, messages)) + self._tools_tokens(),
                    "window": self.ring_window or options["num_ctx"], **self._archive_indicator(),
                }))
            model = self._config.model                       # may change mid-turn (escalation to a bigger model)
            message_id = new_id()
            if self._config.stream_to_user:
                await self._ctx.emit(stream_events.message_start(message_id, model.name))

            self._decide_think(first_step=step == 0)
            turn, message_id = await self._call_model_recovering(messages, message_id, options)
            while turn.done_reason == "repetition" and self._repetition_retries < MAX_REPETITION_RETRIES:
                turn, message_id = await self._resample_degenerate(turn, messages, message_id, options)
            message_id = await args_only_calls.recover(self, turn, message_id)   # bare tool arguments: a call
            from engine.agents.loop.edit_claims import review as review_edit_claims
            message_id = await review_edit_claims(self, turn, message_id)   # rejected edits: narration too
            if self.finish_rule is not None and turn.tool_calls and turn.done_reason != "length" \
                    and self.finish_rule.observe(turn.content, turn.tool_calls, self._tools):
                self._finish_on_summary(turn)                # "done" again, with harmless calls only: final answer
            if not turn.tool_calls and await self._withdraw_echo(turn, message_id):
                self._refund_last_step(step)
                continue                                     # a copy of the previous answer: written again
            if not self._harness_first_seen and not turn.call_failed and model.has_tools:
                from engine.agents.loop.harness_delegation import review_first_step
                if await review_first_step(self, turn, message_id):
                    self._refund_last_step(step)
                    continue                                 # the user asked for an agent, the model answered alone
            if not turn.tool_calls and not turn.call_failed and model.has_tools:
                from engine.agents.loop.capability_check import review_claim
                retry, message_id = await review_claim(self, turn, message_id)
                if retry:
                    self._refund_last_step(step)
                    continue                                 # "uso l'agente di matematica" with no agent called
            if not turn.tool_calls and not turn.call_failed and model.has_tools:
                from engine.agents.loop.final_rewrites import announced_first
                retry, message_id = await announced_first(self, turn, message_id)
                if retry:
                    self._refund_last_step(step)
                    continue                                 # "Attivo ora le ricerche ...": CarlEgid makes the call first
            if not turn.tool_calls and not turn.call_failed:
                from engine.memory.answer_names import review as review_memory_names
                message_id = await review_memory_names(self, turn, message_id)   # memory.strip_names (off: nothing)
                from engine.assistant.style.self_addressee import review as review_addressee
                message_id = await review_addressee(self, turn, message_id)  # agent.addressee_fix (off: nothing)
                from engine.assistant.style.plain_talk import review as review_plain
                message_id = await review_plain(self, turn, message_id)      # agent.plain_conversation (off: nothing)
                from engine.assistant.style.gender_agreement import review as review_gender
                message_id = await review_gender(self, turn, message_id)     # agent.gender_agreement_fix; self_gender always
                from engine.agents.review.present_world import review as review_present
                message_id = await review_present(self, turn, message_id)    # agent.present_world_check (off: nothing)
            if not turn.tool_calls and not turn.call_failed and model.has_tools:
                from engine.agents.loop.final_rewrites import review as review_rewrites
                retry, message_id = await review_rewrites(self, turn, message_id)
                if retry:
                    self._refund_last_step(step)
                    continue                                 # a reminder asks again: the new answer replaces it
            from engine.agents.loop import date_check            # with calls too: their narration, swapped by code
            retry, message_id = await date_check.review(self, turn, message_id)
            if retry:
                self._refund_last_step(step)
                continue                                     # "venerdì 29" on a Thursday: asked once, then corrected
            from engine.agents.chat.continuity import review as review_greeting   # a narration's too (2026-11-22)
            message_id = await review_greeting(self, turn, message_id)   # agent.trim_repeat_greeting (off: nothing)
            self._think_prev_calls = bool(turn.tool_calls)
            # Stored (history of the next turns, the interface) with secrets masked; this turn keeps the real values
            stored_calls = [{**call, "arguments": self._public_arguments(call)} for call in turn.tool_calls]
            saved = self._transcript.add_assistant(turn.content, turn.thinking, stored_calls, model.name, message_id)
            if (turn.content or "").strip():
                file_answer.told(self)                       # the files made so far have been followed by words
            self._last_answer_text = turn.content or ""      # recent content of the next automatic recall
            if self.narration is not None and turn.tool_calls:
                await self.narration.observe(turn.content)  # the narration between steps (repetition guard)
            if self.debug is not None and self.debug.active:
                from engine.agents.modes.debug_mode import observe_text
                observe_text(self, turn.content)             # hypotheses written as a list
                from engine.agents.modes import debug_experiments
                debug_experiments.observe_text(self, turn.content)   # predictions, decisions (off: returns at once)
                from engine.agents.loop.task_ledger_hooks import observe_text as ledger_text
                ledger_text(self, turn.content)
            if self._config.stream_to_user:
                await self._ctx.emit(stream_events.message_end(saved))

            if turn.done_reason == "length" and (turn.tool_calls or turn.unparsed_calls):
                await self._reject_truncated_calls(turn, options)    # never executed: the model repeats them smaller
                continue
            if not turn.tool_calls:
                if turn.call_failed:
                    self._call_failures += 1
                    if self._call_failures > 1:              # it keeps failing: stop here, the turn checks still run
                        self.closed_by_system = True
                        self.stop_reason = "error"
                        return turn.content
                # If the user wrote in the meantime, we do not close: we answer that too
                if await self._safe_point():
                    continue
                if not self._nudge_used and model.has_tools and truncation_nudge_due(
                        turn.content, turn.done_reason, bool(self._agent_setting("truncation_nudge_length_only", True))):
                    logger.info("Answer apparently truncated: sending a reminder to the model")
                    self._nudge_used = True
                    self.add_note(TRUNCATION_NUDGE)
                    continue
                if not (turn.content or "").strip() and not turn.call_failed and not self._empty_nudge_used:
                    logger.info("Final answer without visible text: asking the model to write it")
                    self._empty_nudge_used = True
                    self.add_note(empty_nudge(self._config.coding, model.has_tools, self.modified_files))
                    continue
                if not getattr(self, "_delivery_noted", False) and not model.has_tools:
                    from engine.agents.loop.delivery_check import note as delivery_note
                    note = delivery_note(self, turn.content)
                    if note:                                 # no tools: the note only asks to say so
                        self._delivery_noted = True
                        self.add_note(note)
                        continue
                if self.assist is not None:
                    from engine.coding.assist.loop_hooks import reviewed_reply, turn_end_gate as assist_gate
                    if await assist_gate(self):
                        continue                             # call sites / constraints / probe findings: fix first
                    turn.content = await reviewed_reply(self, turn.content, message_id)  # the answer before the review
                if await self._before_finish_hooks():
                    continue                                 # a project hook failed: the model fixes it first
                if "_evidence_ledger" in self.__dict__:      # agent.evidence_ledger: claims still uncertain, once
                    from engine.coding.knowledge.evidence_hook import turn_end as evidence_end
                    if evidence_end(self):
                        continue
                if self.debug is not None and self.debug.active:
                    from engine.agents.modes.debug_mode import turn_end_gate as debug_gate
                    if await debug_gate(self):
                        continue                             # debugging: unverified fix or leftover DEBUG lines
                if await self._verification_gate():
                    continue                                 # tests found regressions / ineffective tests: fix first
                self.stop_reason = "error" if turn.call_failed else "finished"
                closing = file_answer.empty_answer(self, turn.content)    # files made, no words: a short answer
                return await self._finish_with(closing) if closing else turn.content
            self._step_progress = False
            await self._execute_tool_calls(turn.tool_calls)
            await live_pages.read_due(self)                  # a live fact: CarlEgid opens the pages (loop/live_pages.py)
            self._note_repeated_searches(turn.tool_calls)
            self._persist_step()                             # step boundary: durable task state (task_store.py)
            if self._end_turn_text:
                self.stop_reason = "question"
                return await self._finish_with(self._end_turn_text)       # question to the user: wait for the answer
            if await self._check_repetition():
                self.stop_reason = "stuck"
                return await self._finish_with(self.narration.stop_text())   # the best answer so far, clearly
            if self._config.coding and self._check_stuck():
                self.stop_reason = "stuck"
                return await self._stop_stuck()
            if self.assist is not None:                      # tail recap, escalation to a bigger model
                from engine.coding.assist.loop_hooks import after_step as assist_after_step
                await assist_after_step(self, turn, options, step)
            if self.expert is not None:                      # opt-in external expert: repeated failure / stuck
                await self.expert.after_step(self)
            if not self._config.lean:
                self._maybe_recite(step)                     # long turn: goal + plan + attempts every K steps
            if await self._strategy_check():
                self.stop_reason = "strategy_stop"
                return await self._finish_with(self.attempts.stop_report())   # resets did not help: report, no loop
            if getattr(self, "impasse", None) is not None:   # agent.impasse_rule: note, or a question to the user
                from engine.agents.loop import impasse_hooks
                impasse_stop = await impasse_hooks.after_step(self)
                if impasse_stop:
                    self.stop_reason = "strategy_stop"
                    return await self._finish_with(impasse_stop)

        self.stop_reason = "step_limit"
        self._trace.event("step_limit", chat_budget.stop_text(self))  # the trace is written: steps, or the turn's time
        return await self._finish_with(await self._step_limit_text())   # turn_notices.py: notice, answer or report

    def _step_numbers(self):
        """The step indexes of a run: the configured steps, plus the ones given back while it runs (refund_step)."""
        step = 0
        while step < self._config.max_steps + self.refunded_steps and not (step and chat_budget.must_close(self)):
            yield step
            step += 1

    def refund_step(self) -> None:
        """
        One more step for this run: a tool call that was answered without doing any work (the reviewer's run_tests on
        a target that does not exist, engine/agents/review/reviewer.py) must not use up the run's budget.
        """
        self.refunded_steps += 1

    def _refund_last_step(self, step: int) -> None:
        """
        An answer withdrawn for a rewrite (echo, claim, announced call, harness delegation) on the run's last step: one
        step more, once per run, so the rewrite (or the scheduled harness_call) runs instead of the step-limit notice
        replacing an answer the user already saw vanish (review 2026-10-29).
        """
        budget = self._config.max_steps + self.refunded_steps
        if step + 1 + self.external_steps >= budget and not getattr(self, "_last_step_refunded", False):
            self._last_step_refunded = True
            self.refund_step()

    async def continue_with(self, note: str, max_steps: int) -> str:
        """
        Runs the loop again on the same transcript after a note (a sub-agent's retry after the acceptance check, or a
        follow-up of the main agent to a finished run), with a new step budget. Returns the new final text.
        """
        self._config.max_steps = max(1, int(max_steps))
        self.external_steps = 0
        self.refunded_steps = 0
        self.add_note(note)
        return await self.run()

    async def _run_opening_call(self) -> bool:
        """
        Runs the opening call (consumed once) as a tool call of the turn: an assistant message with the call, its
        result in the transcript and in the chat. True when the result ends the turn (a new question to the user).
        """
        call, execute = self.opening_call
        self.opening_call = None
        message_id = new_id()
        if self._config.stream_to_user:
            await self._ctx.emit(stream_events.message_start(message_id, self._config.model.name))
        saved = self._transcript.add_assistant("", "", [call], self._config.model.name, message_id)
        if self._config.stream_to_user:
            await self._ctx.emit(stream_events.message_end(saved))
        await self._announce_call(call)
        try:
            result = await execute()
        except asyncio.CancelledError:
            self._answer_interrupted([call])
            raise
        except Exception as exc:                             # the turn goes on: the model reads the failure
            logger.warning("Opening call %s failed: %s", call["name"], exc)
            result = ToolResult.failure(f"{type(exc).__name__}: {exc}")
        await self._finish_call(call, result, False)
        self._persist_step()
        return bool(self._end_turn_text)

    def _persist_step(self) -> None:
        """Writes what changed in the task state of the turn (one transaction; never raises)."""
        if self.task_recorder is not None:
            self.task_recorder.checkpoint(self)

    def _finish_on_summary(self, turn: ModelTurn) -> None:
        """
        agent.finish_on_repeated_summary (loop/finish_rules.py): the model announced the end of the work again and
        attached only calls that change nothing (run_tests, a memory update, a read): the text is the final answer and
        the calls are dropped, so the end-of-turn gates run now instead of the turn going on until its budget.
        """
        names = [call["name"] for call in turn.tool_calls]
        logger.info("Completion summary repeated with non-mutating calls only (%s): taken as the final answer",
                    ", ".join(names))
        self._trace.event("finish_on_summary", "repeated completion summary: the attached calls were dropped",
                          problem=False, calls=names)
        if self.task_recorder is not None:
            self.task_recorder.decision("finish_on_summary", "repeated completion summary taken as the final answer",
                                        calls=names)
        turn.tool_calls = []

    async def _finish_with(self, notice: str) -> str:
        """Closes the turn with a message written by the system (stuck notice, question to the user)."""
        self.closed_by_system = True
        if self._config.stream_to_user:
            message_id = new_id()
            await self._ctx.emit(stream_events.message_start(message_id, self._config.model.name))
            await self._ctx.emit(stream_events.token(notice))
            saved = self._transcript.add_assistant(notice, "", [], self._config.model.name, message_id)
            await self._ctx.emit(stream_events.message_end(saved))
        return notice

    async def _safe_point(self) -> bool:
        agent_runs.check_stop()                              # a sub-agent stopped from the agents map ends here
        delivered = bool(self._on_safe_point and await self._on_safe_point())
        if delivered:
            self._note_delivered_messages()                  # turn_notices.py: confirmed, never ignored in silence
        return delivered
