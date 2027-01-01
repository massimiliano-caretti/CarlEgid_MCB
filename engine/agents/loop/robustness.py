"""
Robustness of the agentic loop (mixin of AgentLoop): turn trace, context-full warning, tool calls cut by the
output limit, mid-turn task-state compaction and the slow-first-token diagnosis.
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Awaitable, Callable

from engine.agents.runs import activity
from engine.agents.loop import fresh_restart, model_stall
from engine.agents.loop.common import TRUNCATED_CALL_NOTE, ModelTurn
from engine.agents.loop.task_state_compactor import (DETERMINISTIC_TITLE, FALLBACK_TITLE, MODE_DETERMINISTIC, MODE_OFF,
                                                SUMMARY_MAX_TOKENS, TaskStateCompactor, clean_summary,
                                                checked_summary, compaction_mode, compaction_request, fallback_summary,
                                                task_state_text, turn_request)
from engine.agents.runs.turn_trace import CONTEXT_FULL_RATIO, TurnTrace, context_almost_full, traces_root
from engine.core import stream_events
from engine.core.i18n import msg
from engine.llm.residency import contention

logger = logging.getLogger(__name__)



class RobustnessMixin:
    """Trace, context-full warning, truncated calls, compaction, watchdog (state in AgentLoop.__init__)."""

    # ------------------------------------------------------------------ #
    # Robustness: trace, context-full warning, truncated calls, compaction, slow first token
    # ------------------------------------------------------------------ #

    def _agent_setting(self, name: str, default):
        agent = getattr(getattr(self._services, "settings", None), "agent", None)
        return getattr(agent, name, default) if agent is not None else default

    def _make_trace(self) -> TurnTrace:
        settings = getattr(self._services, "settings", None)
        root = traces_root(settings) if getattr(settings, "paths", None) is not None else None
        return TurnTrace(root, getattr(self._ctx, "conversation_id", None) or "chat",
                         self._trace_mode(), self._agent_setting("trace_keep_days", 30),
                         label=self._config.agent_label, max_total_mb=self._agent_setting("trace_max_total_mb", 500),
                         sample_every=self._agent_setting("trace_sample_every", 0))

    def _trace_mode(self):
        """agent.trace, unless the chat overrides it (chat menu > Trace, task_store.py)."""
        from engine.agents.runs.task_store import chat_trace_mode
        override = chat_trace_mode(self._services, getattr(self._ctx, "conversation_id", None)) \
            if self._config.stream_to_user else None
        return override or self._agent_setting("trace", "off")

    @property
    def trace(self) -> TurnTrace:
        return self._trace

    async def _check_context_full(self, turn: ModelTurn, options: dict) -> None:
        """Visible warning (once per turn) when the prompt fills the context: the backend may cut its beginning."""
        num_ctx = int(options.get("num_ctx") or 0)
        if self._context_warned or not context_almost_full(turn.prompt_eval_count, num_ctx, turn.estimated_tokens):
            return
        self._context_warned = True
        text = msg("Context almost full: the model may not see the start of the conversation")
        logger.warning("Context almost full: %d prompt tokens measured, ~%d estimated, num_ctx %d (%s)",
                       turn.prompt_eval_count, turn.estimated_tokens, num_ctx, self._config.model.name)
        self._trace.event("context_almost_full", text, prompt_eval_count=turn.prompt_eval_count,
                          estimated_tokens=turn.estimated_tokens, num_ctx=num_ctx)
        await self._ctx.status(text)

    async def _reject_truncated_calls(self, turn: ModelTurn, options: dict) -> None:
        """
        The answer was cut by the output limit: its tool calls are incomplete and are NOT executed. Each one
        gets a tool result saying so (a system note when none could be identified); the output limit is
        raised once for the retry when it was a limit of CarlEgid or of the backend, not a full context.
        """
        names = [call["name"] for call in turn.tool_calls]
        logger.warning("Answer cut by the output limit (%d tokens): tool calls not executed: %s",
                       turn.eval_count, names or turn.unparsed_calls)
        self._trace.event("truncated_tool_calls", TRUNCATED_CALL_NOTE, calls=names, eval_count=turn.eval_count,
                          unparsed=turn.unparsed_calls)
        for call in turn.tool_calls:
            note = turn.cut_notes.get(call["id"], TRUNCATED_CALL_NOTE)     # agent.cut_write_resume: its part is kept
            await self._ctx.emit(stream_events.StreamEvent("tool_call", {
                "call_id": call["id"], "name": call["name"], "arguments": self._public_arguments(call),
                "agent": self._config.agent_label,
            }))
            self._transcript.add_tool_result(call, note, [], ok=False)
            await self._ctx.emit(stream_events.StreamEvent("tool_result", {
                "call_id": call["id"], "name": call["name"], "output": note, "ok": False,
                "agent": self._config.agent_label, "attachments": [],
            }))
        if not turn.tool_calls:
            from engine.agents.loop import cut_call             # agent.cut_call_note (off): the limit and the piece size
            self.add_note(cut_call.note(self, turn, options) or f"[System note] {TRUNCATED_CALL_NOTE}")
        self._plan_num_predict_boost(turn, options)

    def _plan_num_predict_boost(self, turn: ModelTurn, options: dict) -> None:
        if self._num_predict_boosted:
            return
        num_ctx = int(options.get("num_ctx") or 0)
        if num_ctx and turn.prompt_eval_count + turn.eval_count >= CONTEXT_FULL_RATIO * num_ctx:
            return                                   # the context was full: a higher output limit would not help
        limit = options.get("num_predict")
        current = limit if isinstance(limit, int) and limit > 0 else turn.eval_count
        if current <= 0:
            return
        boosted = 2 * current
        if num_ctx:
            boosted = min(boosted, max(current, num_ctx // 2))
        if boosted > current:
            self._num_predict_boost, self._num_predict_boosted = boosted, True
            logger.info("Output limit raised from %d to %d tokens for the retry", current, boosted)

    def _take_num_predict_boost(self, options: dict) -> dict:
        """The options of the next call with the raised output limit (once), else unchanged."""
        if not self._num_predict_boost:
            return options
        boosted, self._num_predict_boost = self._num_predict_boost, 0
        return {**options, "num_predict": boosted}

    def _window_state(self):
        getter = getattr(self._transcript, "window_state", None)
        try:
            return getter(self._config.model) if getter else None
        except Exception:
            return None

    async def _compact_task_state(self, state, messages: list[dict], options: dict,
                                  rebuild: Callable[[], Awaitable[list[dict]]]) -> list[dict]:
        """
        The block policy just trimmed old messages in the middle of the turn: a durable task-state summary is inserted
        at the trim point and kept until the next trim. Written by the resident model (side question extending its
        previous request), or, in the deterministic mode of a coding turn, built from the turn's tool log with no
        model call (task_state_compactor.compaction_mode). Any failure keeps the plain trim (`messages`).
        """
        if self._config.lean or not self._agent_setting("task_state_compaction", True) or self._last_request is None:
            return messages                              # lean harness: the plain trim, no extra model call
        await self._pre_compact_hooks()                  # PreCompact hooks (tool_hooks.py; none = nothing runs)
        previous, _ = self._last_request
        last_assistant = max((i for i, m in enumerate(messages) if m.get("role") == "assistant"), default=None)
        tail = messages[last_assistant:] if last_assistant is not None else []
        max_tokens = max(128, int(0.4 * state.budget)) if state.budget else None
        mode = compaction_mode(self._agent_setting("compaction_structured", True))
        if mode == MODE_DETERMINISTIC and self._config.coding:
            # Coding turns: the request, the calls and their outcomes, the files changed, the last test outcome and the
            # open errors are facts the turn already holds; a model summary of them cost ~44 s plus a cold re-read
            summary = self._tool_log_summary(previous + tail, max_tokens, DETERMINISTIC_TITLE)
            self._trace.event("compaction_deterministic", f"task state of {len(summary)} characters from the tool log",
                              problem=False)
        else:
            summary = await self._model_task_state(previous, tail, options, mode != MODE_OFF, max_tokens)
        if not summary:
            return messages
        from engine.agents.loop.task_ledger_hooks import preserve
        summary = preserve(self, summary)            # agent.task_ledger: the must-keep entries, verbatim, never capped
        if fresh_restart.due(self):                  # saturated again: restart from a task summary (agent.fresh_restart)
            restarted = await fresh_restart.restart(self, state, summary, rebuild)
            if restarted is not None:
                return restarted
        state.task_state = task_state_text(summary)
        state.task_state_seq = state.cut_seq
        state.task_state_new = True                  # the next plan drops the oldest messages it replaces
        self.compactions += 1
        logger.info("Mid-turn compaction: task state of %d characters inserted at the trim point", len(summary))
        self._trace.event("compaction", f"task state of {len(summary)} characters", problem=False,
                          summary=state.task_state)
        await self._post_compact_hooks(len(summary))     # agent.hook_extra_events (off: nothing read or run)
        return await rebuild()

    async def _model_task_state(self, previous: list[dict], tail: list[dict], options: dict, structured: bool,
                                max_tokens: int | None) -> str:
        """
        The task state written by the resident model (side question extending its previous request). Structured mode:
        any failure or empty answer falls back to the tool-log summary; plain mode returns "" (the plain trim stays).
        """
        if structured and getattr(self, "_summary_failed", False):     # already failed in this turn: no second wait
            return self._tool_log_summary(previous + tail, max_tokens)
        model = self._config.model
        num_ctx = int(options.get("num_ctx") or 0)
        request = compaction_request(previous, tail, num_ctx, self._tools_tokens())
        if request is None and not structured:
            self._trace.event("compaction_skipped", "no room for the summary request")
            return ""
        await self._ctx.status(msg("Compacting the context: saving the state of the task before older messages are removed"))
        tools = self._tool_schemas()
        started = time.monotonic()
        compactor = TaskStateCompactor(self._services.ollama, model)
        summary = ""
        try:
            if request is not None:
                summary = await compactor.summarize(request, options, tools, max_chars_tokens=max_tokens,
                                                    structured=structured)
            else:
                self._trace.event("compaction_skipped", "no room for the summary request: summary from the tool log")
        except asyncio.CancelledError:
            raise                                    # the turn was stopped: the plain trim is already in place
        except Exception as exc:
            self._trace.event("compaction_failed", f"{type(exc).__name__}: {exc}")
            if not structured:
                logger.warning("Task-state compaction failed, plain trim kept: %s", exc)
                return ""
            logger.warning("Task-state compaction failed, summary built from the tool log: %s", exc)
            request = None                           # no model answer to record
            self._summary_failed = True
        if request is not None:
            usage = compactor.last_usage             # token counts of the call (backend final chunk), {} if unknown
            self.prompt_tokens += int(usage.get("prompt_eval_count") or 0)
            self.output_tokens += int(usage.get("eval_count") or 0)
            # the tokens with their writing time, or the turn's tokens/s is inflated (review 2026-10-29)
            self.eval_seconds = getattr(self, "eval_seconds", 0.0) + (usage.get("eval_duration") or 0) / 1e9
            self._trace.record_call(model=model.name, options=options, messages=compactor.last_request or request,
                                    tools=tools, think=False,
                                    final=usage, content=summary, wall_s=time.monotonic() - started, kind="compaction")
            if not summary:
                self._trace.event("compaction_failed", "empty summary")
                self._summary_failed = True
        if not summary and structured:               # never an empty task state: built from what the turn holds
            return self._tool_log_summary(previous + tail, max_tokens)
        return checked_summary(summary, getattr(self, "_request_text", "") or "", previous + tail)

    def _tool_log_summary(self, messages: list[dict], max_tokens: int | None, title: str = FALLBACK_TITLE) -> str:
        """The task state without a model (task_state_compactor.fallback_summary), capped like a model summary."""
        attempts = getattr(self, "attempts", None)
        try:
            tried = attempts.tried_lines() if attempts is not None else []
        except Exception:
            tried = []
        request = getattr(self, "_request_text", "") or ""
        text = fallback_summary(request, messages,
                                getattr(self, "modified_files", ()), getattr(self, "last_test_ok", None),
                                getattr(self, "recent_errors", ()), tried, title=title,
                                decisions=self._decision_lines(messages, request))
        return clean_summary(text, max_tokens or SUMMARY_MAX_TOKENS)

    def _decision_lines(self, messages: list[dict], request: str) -> list[str]:
        """The decisions and their reasons kept by rules (agent.compaction_decisions; off: none, the summary as before)."""
        from engine.agents.virtual_context import decisions
        if not decisions.enabled(getattr(self._services, "settings", None)):
            return []
        try:
            return decisions.lines(messages, exclude=(request or turn_request(messages),))
        except Exception as exc:                     # a help: the tool-log summary stands without it
            logger.warning("Decisions not kept in the task state: %s", exc)
            return []

    def _start_first_token_watchdog(self, first_chunk: asyncio.Event,
                                    guard: model_stall.StallGuard | None = None) -> asyncio.Task | None:
        delay = float(self._agent_setting("first_token_warning_s", 0) or 0)
        if delay <= 0:
            return None
        return asyncio.create_task(self._first_token_watchdog(first_chunk, delay, guard))

    async def _first_token_watchdog(self, first_chunk: asyncio.Event, delay: float,
                                    guard: model_stall.StallGuard | None = None) -> None:
        """No first token after `delay` s: GPU/memory diagnosis shown to the user, then the abort rule (model_stall)."""
        try:
            await asyncio.wait_for(first_chunk.wait(), delay)
            return
        except asyncio.TimeoutError:
            pass
        await self._warn_slow_first_token(first_chunk, delay)
        if guard is not None and not first_chunk.is_set():
            await model_stall.watch(self, first_chunk, delay, guard)

    async def _warn_slow_first_token(self, first_chunk: asyncio.Event, delay: float) -> None:
        try:
            diagnosis = await contention.diagnose(self._services.ollama, self._config.model.name, delay)
            text = contention.describe(diagnosis)
        except Exception as exc:
            logger.warning("GPU/memory diagnosis failed: %s", exc)
            return
        if first_chunk.is_set():
            return
        activity.report(activity.contention_phase(diagnosis.loaded is False, diagnosis.contended), str(text))
        logger.warning("Slow first token: %s", text)
        self._trace.event("slow_first_token", text)
        await self._ctx.status(text)
