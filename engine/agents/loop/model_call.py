"""
Model call of the agentic loop (mixin of AgentLoop): the streamed request of a step, recovery from malformed
tool calls and degenerate loops, and the escalation of the rest of the turn to a bigger model.
"""

from __future__ import annotations

import asyncio
import logging
import time
from contextlib import aclosing

from engine.agents.runs import activity
from engine.agents.loop.common import (
    MALFORMED_CALL_NOTE, TEXT_TOOLS_NOTE, TOOL_CALL_FAILED_TEXT, ModelTurn, describe_tools_as_text,
    is_tool_call_parse_error,
)
from engine.agents.loop import artifact_draft, constrained_recovery, cut_write, dialect_hooks, endless_call, model_stall, thinking_budget
from engine.agents.chat import context_usage
from engine.agents.tool_choice import tool_telemetry
from engine.agents.strategy.strategy_budget import cold_prefill_stats
from engine.agents.loop.text_call_mask import TextCallMask
from engine.agents.loop.tool_call_repair import FAMILY_FORMATS, parse_arguments_detail, parse_text_tool_calls
from engine.core import stream_events
from engine.core.i18n import msg
from engine.core.ids import new_id
from engine.llm.backends.interruptions import BackendInterrupted
from engine.llm.residency import warm_state
from engine.llm.catalogue import tool_reliability
from engine.llm.context.context_builder import estimate_tokens
from engine.llm.residency.prefill_cache import new_prompt_tokens as new_prompt_tokens_of
from engine.llm.catalogue.model_registry import ModelInfo

logger = logging.getLogger(__name__)
INTERRUPTED_PAUSE_S = 600.0          # a backend that died mid-answer is not used for this model meanwhile


def _desk_plan(loop):
    """DESK-11's streaming desktop planner (engine/tools/desktop/plan_turn.py): None unless desktop_agent.enabled AND
    desktop_agent.streaming_planner are on (off: nothing of it is imported, the call is exactly as before)."""
    section = getattr(getattr(loop._services, "settings", None), "desktop_agent", None)
    if not loop._config.stream_to_user or getattr(section, "streaming_planner", False) is not True \
            or getattr(section, "enabled", False) is not True:
        return None
    from engine.tools.desktop import plan_turn
    return plan_turn.relay_for(loop)



class ModelCallMixin:
    """Model calls of the steps and their recoveries (state in AgentLoop.__init__)."""

    # Models whose slow mode was already noted in this turn (engine/llm/residency/slow_mode.py): one note per model and turn
    _slow_mode_noted: frozenset = frozenset()
    unrecovered_tool_calls = 0                     # set per turn in AgentLoop.__init__ (class default for partial loops)
    _model_retried = False                         # the turn's one retry of a failed model call was used (model_stall.py)
    failed_segment: tuple[str, str] | None = None  # (message id, text written) of the main call that failed last

    # ------------------------------------------------------------------ #
    # Model call
    # ------------------------------------------------------------------ #

    async def _call_model_recovering(self, messages: list[dict], message_id: str,
                                     options: dict) -> tuple[ModelTurn, str]:
        """_call_model_parsed, with the turn's one retry of a call the model server failed (model_stall.py); a step
        stopped by the thinking budget (thinking_budget.py) is asked again with thinking off."""
        if (refused := await self._model_request_hooks(messages, options)):     # agent.hook_extra_events, off: nothing
            return await self._refused_request(refused, message_id)
        try:
            turn, message_id = await self._call_model_parsed(messages, message_id, options)
        except Exception as exc:
            retry = await model_stall.prepare_retry(self, exc, message_id, options)
            if retry is None:
                raise
            message_id, options = retry
            turn, message_id = await self._call_model_parsed(messages, message_id, options)
        return await thinking_budget.after_call(self, turn, messages, message_id, options)

    async def _call_model_parsed(self, messages: list[dict], message_id: str,
                                 options: dict) -> tuple[ModelTurn, str]:
        """
        _call_model, recovering from tool-call parsing failures of the backend (e.g. Ollama: "XML syntax error ...
        element <function> closed by </parameter>") instead of ending the turn:
          1. the same request plus a short note (kept as a step note: the next steps extend this request);
          2. the same request without native tools, the tools described in a note, calls parsed from the text
             (tool_call_repair.parse_text_tool_calls);
          3. a clear notice as the answer of the step (ModelTurn.call_failed): the turn checks still run.
        agent.text_tools_after_parse_errors: from the N-th parse error of the turn on, step 1 is skipped and the REST
        of the turn goes without native tools (the tools note is kept as a step note: the next requests carry it in
        place); the switch is recorded in the trace, the tool telemetry and the run page. Returns (turn, id of the
        message of the answer). Any other error is raised as before.
        """
        text_tools = bool(getattr(self, "_text_tools_turn", False))
        error: Exception | None = None
        for interrupted in (False, True):
            try:
                return await self._call_model(messages, message_id, options, text_tools=text_tools), message_id
            except BackendInterrupted as exc:            # llama-server died mid-answer: once more, on Ollama
                if interrupted:
                    raise
                message_id = await self._after_interruption(exc, message_id)
            except Exception as exc:
                # the retry after an interruption gets the parse-error recovery too (review 2026-10-29)
                if text_tools or not is_tool_call_parse_error(exc):   # text tools: no further fallback, as before
                    raise
                error = exc
                break
        switched = self._count_parse_error()
        self._persist_note(MALFORMED_CALL_NOTE)
        offered = dialect_hooks.definitions(self) if self._tool_schemas() is not None else None
        sentences = bool(getattr(self._services.settings.agent, "tool_listing_sentences", False))
        tools_note = TEXT_TOOLS_NOTE.format(tools=describe_tools_as_text(offered, sentences=sentences))
        if switched:
            self._persist_note(tools_note)
        attempts = [
            (msg("The model wrote a malformed tool call: asking it again"),
             [*messages, {"role": "user", "content": MALFORMED_CALL_NOTE}], False),
            (msg("The tool call is still malformed: asking for it as text"),
             [*messages, {"role": "user", "content": MALFORMED_CALL_NOTE}, {"role": "user", "content": tools_note}],
             True),
        ]
        if switched:
            attempts = attempts[1:]                       # straight to the text attempt: the native one failed enough
        for attempt, (status, retry_messages, text_tools) in enumerate(attempts, start=1):
            logger.warning("Malformed tool call (attempt %d): %s", attempt, error)
            self._trace.event("tool_call_parse_error", f"{type(error).__name__}: {error}", attempt=attempt)
            self.invalid_tool_calls += 1                  # the router's outcome of the turn (route_outcomes.py)
            detail = f"attempt {attempt}" + (" (text tools for the rest of the turn)" if switched else "")
            await tool_telemetry.record_outcomes(self._services, self._trace, self._config.model.name,
                                                 [(tool_telemetry.BACKEND_PARSE_ERROR, detail)])
            await tool_reliability.record_failed_step(self._services, self._config.model.name)
            message_id = await self._restart_segment(message_id)
            await self._ctx.status(status)
            try:
                return await self._call_model(retry_messages, message_id, options, text_tools=text_tools), message_id
            except Exception as exc:
                if not is_tool_call_parse_error(exc):
                    raise
                error = exc
                if self._count_parse_error() and not text_tools:
                    switched = True
                    self._persist_note(tools_note)        # the text attempt comes next; later steps keep its note
        self.invalid_tool_calls += 1
        self.unrecovered_tool_calls += 1                  # until a usable call follows (_track_unrecovered)
        await tool_telemetry.record_outcomes(self._services, self._trace, self._config.model.name,
                                             [(tool_telemetry.BACKEND_PARSE_ERROR, "unrecovered")])
        await tool_reliability.record_failed_step(self._services, self._config.model.name)
        logger.warning("Malformed tool calls not recovered: the step ends with a notice (%s)", error)
        self._trace.event("tool_call_unrecovered", f"{type(error).__name__}: {error}")
        message_id = await self._restart_segment(message_id)
        notice = TOOL_CALL_FAILED_TEXT.format(count=len(attempts) + 1, error=str(error)[:200])
        if self._config.stream_to_user:
            await self._ctx.emit(stream_events.token(notice))
        return ModelTurn(content=notice, done_reason="error", call_failed=True), message_id

    def _count_parse_error(self) -> bool:
        """
        One more backend parse error in this turn. At agent.text_tools_after_parse_errors (0 = never) the rest of the
        turn runs with the tools described as text; True when that switch happens now (recorded for the trace, the
        tool telemetry detail and the run page).
        """
        self._parse_errors = getattr(self, "_parse_errors", 0) + 1
        agent = getattr(getattr(self._services, "settings", None), "agent", None)
        limit = int(getattr(agent, "text_tools_after_parse_errors", 0) or 0) if agent is not None else 0
        if limit <= 0 or self._parse_errors < limit or getattr(self, "_text_tools_turn", False):
            return False
        self._text_tools_turn = True
        logger.info("%d tool-call parse errors in this turn: the tools are described as text for the rest of it",
                    self._parse_errors)
        self._trace.event("text_tools_switch", f"{self._parse_errors} backend parse errors: text tools for the rest "
                          "of the turn", problem=False, parse_errors=self._parse_errors)
        recorder = getattr(self, "task_recorder", None)
        if recorder is not None:
            recorder.decision("text_tools", f"after {self._parse_errors} tool-call parse errors the rest of the turn "
                              "runs with the tools described as text", parse_errors=self._parse_errors)
        return True

    async def _resample_degenerate(self, turn: ModelTurn, messages: list[dict], message_id: str,
                                   options: dict) -> tuple[ModelTurn, str]:
        """The model looped (same lines over and over): the same request again with resampling options."""
        from engine.coding.assist.repetition_guard import resample_options

        self._repetition_retries += 1
        logger.info("Degenerate repetition in the answer: resampling (attempt %d)", self._repetition_retries)
        await self._ctx.status(msg("The model was repeating itself: trying again"))
        message_id = await self._restart_segment(message_id)
        return await self._call_model_recovering(messages, message_id,
                                                 resample_options(options, self._repetition_retries))

    async def switch_model(self, target: ModelInfo, reason: str) -> None:
        """
        Escalation (engine/coding/assist/escalation.py): the rest of the turn runs on a bigger model. Everything
        sized to the model is recomputed (tool schemas, reply reserve, thinking, system prompt, window); the
        bigger model gets a handoff note with what was tried. The prompt cache is lost anyway (another model).
        """
        from engine.coding.assist.escalation import handoff_note

        previous = self._config.model
        self._adopt_model(target)
        self.add_note(handoff_note(previous.name, self.attempts.attempts_text() if self.attempts else "",
                                   self.requirements.numbered() if self.requirements else "",
                                   str(getattr(self._ctx, "language", "") or "")))
        logger.info("Escalation %s -> %s: %s", previous.name, target.name, reason)
        self._trace.event("escalation", f"{previous.name} -> {target.name}: {reason}", problem=False)
        if self.task_recorder is not None:
            self.task_recorder.decision("escalation", f"{previous.name} -> {target.name}: {reason}")
        await self._ctx.status(msg("Handing the task to the bigger model {model}: {reason}", model=target.name,
                                   reason=reason))

    def _adopt_model(self, target: ModelInfo) -> None:
        """The rest of the turn runs on `target` (escalation, architect -> editor): what is sized to the model is reset."""
        self._config.model = target
        self._ctx.model_name = target.name
        self._schema_cache = None
        self._turn_reply_tokens = None
        self._think_decision = None
        self._stable_prompt = None
        self._window_started = False
        self._steps_without_progress = 0
        self._consecutive_failures.clear()
        if self.attempts is not None:
            self.attempts.progress()                      # the new model is not stopped by the old attempts

    async def _after_interruption(self, exc: Exception, message_id: str) -> str:
        """
        A backend stopped in the middle of the answer (BackendInterrupted): the partial answer is withdrawn and the
        backend paused for the model (INTERRUPTED_PAUSE_S, the call goes to Ollama); the caller asks the same request
        once more (a second interruption is raised as before). Returns the id of the new segment.
        """
        logger.warning("The backend stopped mid-answer (%s): the step is asked again", exc)
        self._trace.event("backend_interrupted", str(exc)[:300], problem=True)
        dispatch = getattr(getattr(self._services, "ollama", None), "dispatch", None)
        if dispatch is not None and hasattr(dispatch, "_cooldown_until"):
            dispatch._cooldown_until[getattr(exc, "model", self._config.model.name)] = time.time() + INTERRUPTED_PAUSE_S
        message_id = await self._restart_segment(message_id)
        await self._ctx.status(msg("The local model server stopped in the middle of the answer: asking again"))
        return message_id

    async def _restart_segment(self, message_id: str) -> str:
        """The streamed segment of a failed call is closed (nothing saved); a new one starts. Returns its id."""
        if not self._config.stream_to_user:
            return message_id
        await self._ctx.emit(stream_events.message_end({"id": message_id, "role": "assistant", "content": ""}))
        new_message_id = new_id()
        await self._ctx.emit(stream_events.message_start(new_message_id, self._config.model.name))
        return new_message_id

    def _persist_note(self, text: str) -> None:
        """A note that is part of the request being sent right now: kept after the last message (if possible)."""
        keep = getattr(self._transcript, "add_step_note", None)
        if keep is not None:
            keep(text)

    async def _call_model(self, messages: list[dict], message_id: str, options: dict,
                          text_tools: bool = False) -> ModelTurn:
        """text_tools: the request goes without native tool definitions (calls are parsed from the text)."""
        model = self._config.model
        tools = None if text_tools else self._tool_schemas()
        think = self._step_think()
        from engine.agents.loop import stable_prefix         # agent.stable_prefix: the history renders the same
        stable_prefix.before_call(self, messages, think)     # with thinking on and off (off by default)
        turn = ModelTurn(estimated_tokens=sum(estimate_tokens(m) for m in messages) + (0 if text_tools else self._tools_tokens()))
        raw_calls: list[dict] = []
        final: dict = {}
        if (seed := getattr(self._ctx, "seed", None)) is not None and "seed" not in options:
            options = {**options, "seed": int(seed)}        # a repeatable turn (S4): a resample keeps its own seed
        self._last_request = (messages, options)
        self.failed_segment = None
        if self._config.stream_to_user:                    # main model of the chat: "/context" breaks this request down
            context_usage.record(self._ctx.conversation_id, messages, 0 if text_tools else self._tools_tokens(),
                                 options.get("num_ctx"), model.name)
        if getattr(model, "source", "ollama") == "ollama":    # another program's model in use: wait for its turn
            from engine.llm.residency.external_turns import wait_for_turn
            await wait_for_turn(self._services, model.name, self._ctx.status)
        if self._services.ollama.gpu.generation_busy:
            await self._ctx.status(msg("Waiting for the GPU: an image or video generation is in progress"))
        activity.step_start(model.name, options.get("num_ctx"), turn.estimated_tokens, main=self._config.stream_to_user,
                            loaded=activity.model_loaded(self._services.ollama, model.name),
                            gpu_busy=self._services.ollama.gpu.generation_busy,
                            think=self._think_decision.as_trace() if self._think_decision is not None else None)
        started = time.monotonic()
        first_chunk = asyncio.Event()
        first_token_s: float | None = None
        guard = model_stall.StallGuard(cpu_by_choice=options.get("num_gpu") == 0)
        watchdog = self._start_first_token_watchdog(first_chunk, guard)
        from engine.coding.assist.loop_hooks import stream_guard
        content_guard, thinking_guard = stream_guard(self), stream_guard(self)
        degenerate = None
        budget, over_budget = thinking_budget.guard(self, think), False      # agent.coding_thinking_budget
        # The main agent's step keeps the chat warm in the model's cache (the memory clock of the chat bar)
        warm_token = warm_state.enter_main_call() if self._config.stream_to_user else None
        # The streamed pieces are kept as lists and joined once (I218 P1-4): `turn.content += piece` on an attribute
        # copies the whole text per token (quadratic: 0.7 s of a 60k-token answer, measured)
        content_parts: list[str] = []
        thinking_parts: list[str] = []
        # a call written as text is held back from the chat while it streams (engine/agents/loop/text_call_mask.py)
        mask = TextCallMask() if self._config.stream_to_user and (tools or text_tools or self._tools) else None
        draft = artifact_draft.relay_for(self)             # an artifact being written: its live preview
        desk = _desk_plan(self)                            # a ```desk block: each step runs as it is written
        cut, asked = cut_write.collector(self, options)    # agent.cut_write_resume (off: None, the same options)
        asked, call_watch = endless_call.with_ceiling(self, asked, think), endless_call.Watch()
        from engine.agents.strategy.turn_deadline import step_seconds     # None: no time budget from the caller
        try:
            # aclosing: even if the turn is interrupted the stream closes and frees the GPU right away
            stream = self._services.ollama.chat_stream(model.name, messages, tools=tools, think=think, options=asked)
            try:
                async with aclosing(stream), asyncio.timeout(step_seconds(self)) as guard.scope:
                    async for chunk in stream:
                        if first_token_s is None:
                            first_token_s = time.monotonic() - started
                            first_chunk.set()
                        message = chunk.get("message") or {}
                        if not self._config.stream_to_user:
                            activity.chunk(message)             # streamed fragments are counted by the broadcast
                        if message.get("thinking"):
                            thinking_parts.append(message["thinking"])
                            if self._config.stream_to_user:
                                await self._ctx.emit(stream_events.thinking(message["thinking"]))
                            if thinking_guard is not None and thinking_guard.feed(message["thinking"]):
                                degenerate = thinking_guard
                            if budget is not None and not content_parts and not raw_calls \
                                    and budget.feed(message["thinking"]):
                                over_budget = True              # thought too long: asked again without thinking
                        if message.get("content"):
                            content_parts.append(message["content"])
                            shown = mask.feed(message["content"]) if mask is not None else message["content"]
                            if self._config.stream_to_user and shown:
                                await self._ctx.emit(stream_events.token(shown))
                            if content_guard is not None and content_guard.feed(message["content"]):
                                degenerate = content_guard
                            if desk is not None:
                                desk.feed(message["content"])
                        raw_calls += message.get("tool_calls") or []
                        if cut is not None:
                            cut.feed(chunk)
                        if message.get("tool_call_delta") and call_watch.feed(message):
                            degenerate = call_watch
                        if draft is not None:
                            await artifact_draft.relay_chunk(self, draft, message, bool(mask is not None and mask.held))
                        if degenerate is not None or over_budget:   # looping / over budget: stop (frees the GPU)
                            break
                        if desk is not None and desk.stopped:     # the desktop was stopped: nothing more is written
                            break
                        if chunk.get("done"):               # final chunk: Ollama reports the token counts of the call
                            final = chunk
                            self.steps += 1
                            self.prompt_tokens += chunk.get("prompt_eval_count") or 0
                            self.output_tokens += chunk.get("eval_count") or 0
                            self.eval_seconds += (chunk.get("eval_duration") or 0) / 1e9
            finally:                                    # one join, whatever ends the stream
                turn.content, turn.thinking = "".join(content_parts), "".join(thinking_parts)
        except asyncio.CancelledError:
            if desk is not None:
                desk.abort("the answer was stopped")
            # The user stopped the answer: we save what was generated so far
            if self._config.stream_to_user and (turn.content or turn.thinking):
                self._transcript.add_assistant(turn.content + "\n\n*[answer interrupted]*", turn.thinking, [], model.name, message_id)
                self._interrupted_text_saved = bool((turn.content or "").strip())   # file_answer.on_stop: an answer
            raise
        except Exception as exc:
            if desk is not None:
                desk.abort("the model call failed")
            exc = guard.converted(exc)
            self._trace.record_call(model=model.name, options=options, messages=messages, tools=tools, think=think,
                                    content=turn.content, thinking=turn.thinking, first_token_s=first_token_s,
                                    wall_s=time.monotonic() - started, error=f"{type(exc).__name__}: {exc}")
            if self._config.stream_to_user:
                self.failed_segment = (message_id, turn.content)
            raise exc
        finally:
            warm_state.exit_main_call(warm_token)
            if watchdog is not None:
                watchdog.cancel()
        await artifact_draft.relay_end(self, draft)
        if desk is not None:                               # every step written runs (or not) before the reply ends
            if degenerate is not None:
                desk.abort("the reply repeated itself")
            await desk.finish(complete=not over_budget and final.get("done_reason") != "length")

        if degenerate is not None:
            from engine.coding.assist.repetition_guard import trim_degenerate
            turn.content, turn.thinking = trim_degenerate(turn.content), trim_degenerate(turn.thinking)
            turn.done_reason = "repetition"
            self.steps += 1
            self._trace.event("repetition", degenerate.reason or "degenerate loop", problem=False)
            self._trace.record_call(model=model.name, options=options, messages=messages, tools=tools, think=think,
                                    content=turn.content, thinking=turn.thinking, first_token_s=first_token_s,
                                    wall_s=time.monotonic() - started, error="repetition")
            return turn
        if over_budget:
            turn.done_reason = thinking_budget.OVER_BUDGET       # not a step: the same step is asked again
            self._trace.event("think_budget", f"thinking stopped after ~{budget.tokens} tokens (budget {budget.limit}): "
                              "the step is asked again with thinking off", problem=False)
            self._trace.record_call(model=model.name, options=options, messages=messages, tools=tools, think=think,
                                    content=turn.content, thinking=turn.thinking, first_token_s=first_token_s,
                                    wall_s=time.monotonic() - started, error="think_budget")
            return turn
        argument_steps: list[str] = []                 # how the arguments of each native call were read (telemetry)
        text_formats: list[str] = []                   # the format of each call recovered from the text (telemetry)
        for raw in raw_calls:
            function = (raw.get("function") if isinstance(raw, dict) else None) or {}
            if not isinstance(function, dict):
                function = {}
            if function.get("name") and isinstance(function["name"], str):
                arguments, step = parse_arguments_detail(function.get("arguments"))
                turn.tool_calls.append({"id": new_id(), "name": function["name"], "arguments": arguments})
                argument_steps.append(step)
            else:
                turn.unparsed_calls += 1
        if not turn.tool_calls and turn.content and self._tools:
            # Calls written in the text instead of the native format: they are recovered
            from engine.llm.catalogue.model_families import profile_for
            family = profile_for(model, getattr(self._services, "settings", None))   # family formats (Llama, Gemma...)
            # A model measured weak at tool calls (engine/llm/catalogue/model_card.py): every family format is tried
            formats = tuple(FAMILY_FORMATS) if getattr(self, "measured_weak", False) else family.extra_call_formats
            names, schemas = dialect_hooks.known_calls(self)      # a tool dialect: its standard names too
            recovered, cleaned = parse_text_tool_calls(turn.content, names, schemas, formats,
                                                       report=text_formats)
            if recovered:
                logger.info("Recovered %d calls written in the text: %s", len(recovered), [c["name"] for c in recovered])
                turn.tool_calls = [{"id": new_id(), **call} for call in recovered]
                turn.content = cleaned
            from engine.agents.loop import edit_blocks
            edit_blocks.recover(self, turn, text_formats)   # text SEARCH/REPLACE edit blocks (agent.text_edit_blocks)
        if cut_write.resolve(self, turn, final, cut, options):     # a write_file cut at the limit: its part is kept
            text_formats.append("cut_write")                # it was in the text: not shown
        if mask is not None and not text_formats:           # nothing recovered from the held text: it is shown now
            held = mask.release()
            if held:
                await self._ctx.emit(stream_events.token(held))
        if getattr(self._config, "lean_mode", False):      # agent.coding_lean_mode: finish, insert, a folder viewed
            from engine.agents.loop import lean_mode
            lean_mode.prepare_calls(self, turn)
        dialect_hooks.inbound(self, turn.tool_calls)        # a tool dialect's calls -> CarlEgid's, before any reader
        turn.done_reason = str(final.get("done_reason") or "")
        turn.prompt_eval_count = int(final.get("prompt_eval_count") or 0)
        turn.eval_count = int(final.get("eval_count") or 0)
        # The part of the prompt Ollama really read (the rest was in its cache): engine/llm/residency/prefill_cache.py
        new_prompt_tokens = new_prompt_tokens_of(self._services.ollama, final)
        record_prefill = getattr(getattr(self._services, "memory_planner", None), "record_prefill", None)
        if record_prefill is not None:                  # measured prefill speed (context size on CPU-only machines)
            if not cold_prefill_stats(getattr(self._services, "settings", None)):
                record_prefill(model.name, turn.prompt_eval_count, (final.get("prompt_eval_duration") or 0) / 1e9)
            elif new_prompt_tokens is not None:         # a cache hit does not measure the reading speed
                record_prefill(model.name, new_prompt_tokens, (final.get("prompt_eval_duration") or 0) / 1e9)
        activity.step_end(turn.eval_count, turn.prompt_eval_count, (final.get("eval_duration") or 0) / 1e9,
                          options.get("num_ctx"), main=self._config.stream_to_user, prompt_read=new_prompt_tokens,
                          prompt_seconds=(final.get("prompt_eval_duration") or 0) / 1e9)
        if self._config.stream_to_user and turn.prompt_eval_count:
            # The context ring follows the model's own count on the context the loaded model really has: the event
            # before the call is an estimate, this one is measured
            used = warm_state.measured_prompt(turn.prompt_eval_count, turn.estimated_tokens) + turn.eval_count
            loaded = activity.loaded_context(self._services.ollama, model.name) or int(options.get("num_ctx") or 0)
            window = max(getattr(self, "ring_window", 0) or 0, loaded)   # the recommended maximum (context_growth)
            await self._ctx.emit(stream_events.StreamEvent("context_usage", {
                "used": used, "window": window, "measured": True, **self._archive_indicator()}))
        self._trace.record_call(model=model.name, options=options, messages=messages, tools=tools, think=think,
                                final=final, tool_calls=turn.tool_calls, content=turn.content, thinking=turn.thinking,
                                first_token_s=first_token_s, wall_s=time.monotonic() - started,
                                prefill_new_tokens=new_prompt_tokens)
        from engine.agents.loop import date_check
        date_check.note_reasoning(self, turn)           # a weekday stated in a coding step: the truth, once
        outcomes = self._call_outcomes(turn, argument_steps, text_formats)
        self.invalid_tool_calls += sum(1 for outcome, _ in outcomes if outcome in tool_telemetry.INVALID)
        await tool_telemetry.record_outcomes(self._services, self._trace, model.name, outcomes)
        recovered: set[str] = set()
        if turn.tool_calls and turn.done_reason != "length" and constrained_recovery.wanted(
                getattr(self._services, "settings", None), model.name, getattr(self, "constrained_recovery", None)):
            recovered = await self._recover_invalid_calls(turn, messages, options, model.name)   # X1 (off by default)
        self._track_unrecovered(turn, outcomes, recovered)
        # Tool-call reliability of the model (engine/llm/catalogue/tool_reliability.py): did this step, offered tools, call one?
        await tool_reliability.record_step(self._services, model.name, outcomes, offered=bool(tools) or text_tools,
                                           calls=turn.tool_calls, recovered=recovered)
        await self._check_context_full(turn, options)
        await self._watch_speed(model.name, turn.eval_count, (final.get("eval_duration") or 0) / 1e9)
        return turn

    async def _watch_speed(self, model_name: str, eval_tokens: int, eval_s: float) -> None:
        """Slow mode (engine/llm/residency/slow_mode.py): far below the model's own usual speed -> log, one re-plan, a note."""
        from engine.llm.residency import slow_mode

        slow = await slow_mode.observe_call(self._services, model_name, eval_tokens, eval_s)
        if slow is None or model_name in self._slow_mode_noted:
            return
        self._slow_mode_noted = self._slow_mode_noted | {model_name}
        note, data = await slow_mode.handle(self._services, slow)
        self._trace.event("slow_mode", note, problem=False, **data)
        await self._ctx.status(note)

    async def _recover_invalid_calls(self, turn: ModelTurn, messages: list[dict], options: dict,
                                     model_name: str) -> set[str]:
        """
        Each call with unusable arguments: asked again ONCE, constrained to its tool's schema (constrained_recovery.py).
        Returns the ids of the calls recovered.
        """
        recovered: set[str] = set()
        for call in turn.tool_calls:
            tool = self._tools.get(call["name"])
            schema = tool.definition().input_schema if tool is not None else None
            problem = constrained_recovery.problem_of(call, schema) if tool is not None else None
            if problem is None or not constrained_recovery.usable_schema(schema):
                continue
            arguments = await constrained_recovery.recover_call(self._services.ollama.chat, model_name, messages,
                                                                turn.content, call, schema, problem, options)
            if arguments is not None:
                call["arguments"] = arguments
                recovered.add(call.get("id", ""))
            self.recovered_tool_calls += arguments is not None
            self._trace.event("constrained_recovery", f"{call['name']}: {problem} -> {'recovered' if arguments is not None else 'not recovered'}",
                              problem=arguments is None, tool=call["name"], recovered=arguments is not None,
                              reason=problem[:120], model=model_name)
        return recovered

    def _track_unrecovered(self, turn: ModelTurn, outcomes: list[tuple[str, str]], recovered: set[str]) -> None:
        """
        The invalid calls the turn did NOT recover from (the router's failed-turn signal, route_outcomes.py): an invalid
        call counts until a usable call follows it in the turn (the model got back on track: a repaired, re-asked or
        retried call is not a failure); a call fixed by the constrained recovery never counts. outcomes: _call_outcomes
        (the unparsed calls first, then one per call).
        """
        calls = [None] * (len(outcomes) - len(turn.tool_calls)) + list(turn.tool_calls)
        for call, (outcome, _) in zip(calls, outcomes):
            if outcome not in tool_telemetry.INVALID:
                self.unrecovered_tool_calls = 0
            elif call is None or call.get("id") not in recovered:
                self.unrecovered_tool_calls += 1

    def _call_outcomes(self, turn: ModelTurn, argument_steps: list[str], text_formats: list[str]) -> list[tuple[str, str]]:
        """
        One telemetry outcome per call of this answer (engine/agents/tool_choice/tool_telemetry.py): an answer cut by the
        length limit makes every call "truncated" (they are not executed); otherwise each call is classified.
        """
        if turn.done_reason == "length" and (turn.tool_calls or turn.unparsed_calls):
            return [(tool_telemetry.TRUNCATED, "")] * (len(turn.tool_calls) + turn.unparsed_calls)
        outcomes = [(tool_telemetry.UNNAMED, "")] * turn.unparsed_calls
        recovered = bool(text_formats) and not argument_steps
        for index, call in enumerate(turn.tool_calls):
            tool = self._tools.get(call["name"])
            outcomes.append(tool_telemetry.classify_call(
                call["name"], call.get("arguments") or {},
                argument_steps[index] if not recovered and index < len(argument_steps) else None,
                self._tools, tool.definition().input_schema if tool is not None else None,
                text_formats[index] if recovered and index < len(text_formats) else None))
        return outcomes
