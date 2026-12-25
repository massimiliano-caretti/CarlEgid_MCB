"""
Prompt side of the agentic loop (mixin of AgentLoop): options and messages of every model call (prompt-cache
contract: each request extends the previous one), side questions, the initial analysis, the requirements
checklist with the Intent Contract (engine/agents/intent, agent.intent_contract) and the step notes.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from contextlib import aclosing

from engine.agents.loop import adaptive_thinking, context_growth, dialect_hooks
from engine.agents.loop.common import analysis_note, analysis_request
from engine.agents.prompts.prompts import PromptParts
from engine.core import stream_events
from engine.core.i18n import msg
from engine.llm.context.context_builder import estimate_text_tokens, expected_reply_tokens
from engine.storage.conversation_store.turn_snapshot import chat_messages

logger = logging.getLogger(__name__)


class PromptMixin:
    """Messages, options and notes of the model calls of a turn (state in AgentLoop.__init__)."""
    ring_window = 0                                   # the context ring's maximum (context_growth.ring_window)

    # Intent Contract of the turn (engine/agents/intent; None when agent.intent_contract is off or not built), the
    # previous turn's contract (continuity of a follow-up, set by the chat runner) and whether the turn runs without
    # a user to ask (automation / benchmark)
    intent = None
    previous_intent = None
    intent_autonomous = False
    # One of the user's links was read in this turn / the "read the user's links first" reminder was given
    # (engine/agents/intent/links.py)
    user_link_read = False
    link_reminder_given = False
    # One plan per turn (agent.one_plan_per_turn, engine/agents/loop/one_plan.py): the decision of the turn (None = not
    # taken yet) and the requirements extraction left to the analysis call (None = none pending)
    _one_plan_decided = None
    _one_plan = None

    # ------------------------------------------------------------------ #
    # Prompt, initial analysis and progress check
    # ------------------------------------------------------------------ #

    async def _step_messages(self, parts: PromptParts, turn_note: str, extra_tokens: int = 0) -> tuple[dict, list[dict]]:
        """
        Options and messages of a call to the main model. The note of the turn is kept by the transcript with
        the user message of the turn; the window follows the block policy of the context builder: the
        messages of a step are those of the previous step plus the new ones (prompt cache of the backend).
        extra_tokens: room for something the caller appends at the end (side questions).
        """
        model = self._config.model
        if not self._recall_tool_decided:             # first request of the turn: the tool list is fixed from here
            self._recall_tool_decided = True
            self._offer_recall_tool(parts)
            from engine.agents.loop.turn_tools import offer_turn_tools
            offer_turn_tools(self)                    # run_helper / code_mode: only with their settings on
        from engine.agents.loop import prefill_budget, step_options    # on the first turn: not at start-up
        tools_tokens, reply_tokens, asked_extra = self._tools_tokens(), self._reply_tokens(), extra_tokens
        options, reserve = await step_options.planned(self, model, parts.stable, turn_note, tools_tokens, reply_tokens)
        extra_tokens += reserve                      # the turn's reply room beyond a chat answer (step_options.py)
        self._transcript.set_turn_note(turn_note)
        if self._recall_due:                         # appended as a step note, like any other note
            self._recall_due = False
            await self._auto_recall(parts, options, tools_tokens + extra_tokens)
        self._flush_notes()
        # Mid-turn trim (the cut of the window moves inside the turn): the task state is summarized first
        state = self._window_state() if self._window_started else None
        trims_before = state.trims if state is not None else 0

        async def build() -> list[dict]:
            return await self._transcript.build_messages(parts.stable, model, options["num_ctx"],
                                                         reserved_tokens=tools_tokens + extra_tokens,
                                                         turn_start=not self._window_started)
        messages = await build()
        self._window_started = True
        options = await context_growth.fit(self, model, options, messages, tools_tokens + extra_tokens, reply_tokens,
                                           reply_reserved=reserve)
        self.ring_window = context_growth.ring_window(self, model, options)     # the maximum the context ring shows
        if state is not None and state.trims != trims_before:
            messages = await self._compact_task_state(state, messages, options, build)
        if await prefill_budget.review(self, messages):   # a cold read over the turn's budget: compacted, or routed
            parts = await self._prompt_parts()
            return await self._step_messages(parts, self._turn_note_for(parts), asked_extra)
        return options, dialect_hooks.outbound(self, messages)   # a tool dialect: its form last

    def _reply_tokens(self) -> int:
        """Output expected from a call of this turn (reply reserve), fixed at the first step: the budget stays stable."""
        if self._turn_reply_tokens is None:
            config = self._config
            from engine.agents.loop.thinking_budget import reserve_tokens     # small models: the thinking budget
            self._turn_reply_tokens = expected_reply_tokens(
                coding=config.coding, thinking=self._think_mode() in (adaptive_thinking.ALWAYS, adaptive_thinking.ADAPTIVE),
                num_predict=(config.options or {}).get("num_predict"), tool_names=tuple(self._tools),
                thinking_tokens=reserve_tokens(getattr(self._services.settings, "agent", None), config.model,
                                               config.coding))
        return self._turn_reply_tokens

    def _tool_schemas(self) -> list[dict] | None:
        """Tool definitions sent to the model, computed once per set of tools (identical at every step)."""
        if not (self._config.model.has_tools and self._tools):
            return None
        key = tuple(self._tools)
        if self._schema_cache is None or self._schema_cache[0] != key:
            schemas = dialect_hooks.schemas(self)            # a tool dialect's names (default: the tools' own)
            self._schema_cache = (key, schemas, len(json.dumps(schemas, ensure_ascii=False)) // 3)
        return self._schema_cache[1]

    def _tools_tokens(self) -> int:
        """Tokens taken by the tool definitions (the format of Qwen models is verbose: ~1 token every 3 characters)."""
        return self._schema_cache[2] if self._tool_schemas() is not None else 0

    async def side_query(self, request: str, max_answer_tokens: int = 600, with_tools: bool = True) -> str:
        """
        One more question to the main model (e.g. the final review) that EXTENDS the conversation of the turn:
        same system prompt, tools, options and history, plus the request at the end. This way the backend
        reuses its prompt cache instead of evaluating a different prompt (and losing the cached conversation).
        Nothing is saved in the chat. Returns the text of the answer ("" if the model does not answer in text).
        """
        from engine.agents.strategy import turn_deadline
        closing = getattr(self, "_closing_report", False) is True       # the closing report itself (deadline_close.py)
        if (fit := turn_deadline.question(self, max_answer_tokens, closing)) is None:
            return ""                                    # the caller's time budget: no time for another question
        model = self._config.model
        parts = await self._prompt_parts()
        turn_note = self._turn_note_for(parts)
        options, messages = await self._step_messages(parts, turn_note,
                                                      extra_tokens=estimate_text_tokens(request) + max_answer_tokens)
        messages.append({"role": "user", "content": request})
        think = self._turn_think() and not closing
        options = {**options, "num_predict": fit.tokens * (3 if think else 1)}
        tools = self._tool_schemas() if with_tools else None
        reply = await fit.wait(self._services.ollama.chat(model.name, messages, tools=tools, think=think, options=options))
        return reply.get("content") or ""

    async def answer_context(self, extra_tokens: int = 0) -> tuple[dict, list[dict], list[dict] | None, bool | None]:
        """
        (options, messages, tool definitions, think) of the turn as they were right BEFORE its final answer
        (the last assistant message without tool calls is left out). Heavy mode writes alternative final
        answers from here: same prefix as the steps of the turn, so the backend reuses its prompt cache.
        """
        parts = await self._prompt_parts()
        options, messages = await self._step_messages(parts, self._turn_note_for(parts), extra_tokens=extra_tokens)
        if messages and messages[-1].get("role") == "assistant" and not messages[-1].get("tool_calls"):
            messages = messages[:-1]
        return options, messages, self._tool_schemas(), self._turn_think()

    def _turn_note_for(self, parts: PromptParts) -> str:
        """
        Context note of the turn, computed ONCE (at the first request of the turn, whatever it is: requirements
        question, initial analysis or step 1) and then reused unchanged: this way the messages sent to Ollama keep
        the same prefix for the whole turn (cache). What is learnt later (requirements, analysis, verification...)
        is appended as a step note (add_note), never edited into this one.
        """
        if not self._turn_note and parts.dynamic:
            self._turn_note = parts.dynamic
        return self._turn_note

    async def _prompt_parts(self) -> PromptParts:
        """
        System prompt (stable part) and note of the turn. The stable part is fixed at the first request of the
        turn: a memory saved or a project note changed during the turn must not rewrite the start of the prompt
        (the whole prompt cache would be lost); the next turn sees the update.
        """
        prompt = await self._build_system_prompt()
        parts = dialect_hooks.prompt_parts(self, prompt if isinstance(prompt, PromptParts) else PromptParts(prompt))
        if self._stable_prompt is None:
            single_plan = self._single_plan_active()
            if single_plan or self._one_plan_active():   # the initial analysis is the plan: no second plan at step 2
                from engine.agents.prompts.prompts import without_plan_step
                parts = PromptParts(without_plan_step(parts.stable), parts.dynamic)
            if single_plan and "update_working_memory" in self._tools:   # still callable by name
                self._hidden_tools["update_working_memory"] = self._tools.pop("update_working_memory")
            self._stable_prompt = parts.stable
        elif parts.stable != self._stable_prompt:
            parts = PromptParts(self._stable_prompt, parts.dynamic)
        return parts

    def _needs_initial_analysis(self) -> bool:
        """Only in coding mode and if the model is not already reasoning by itself (thinking)."""
        model = self._config.model
        if getattr(self, "architect_plan", None) is not None and self._config.coding and not self._analysis:
            return True                                  # architect -> editor: the architect's description first
        return (self._config.coding and self._config.initial_analysis and model.has_tools
                and self._think_mode() != adaptive_thinking.ALWAYS and not self._analysis)

    def _single_plan_active(self) -> bool:
        """agent.coding_single_plan: the analysis is the only plan. In every coding turn, analysed or not: the system
        prompt and the tools must not change from one turn of a chat to the next (prefix cache)."""
        agent = getattr(getattr(self._services, "settings", None), "agent", None)
        return bool(self._config.coding and getattr(agent, "coding_single_plan", False))

    def _one_plan_active(self) -> bool:
        """
        agent.one_plan_per_turn in a turn whose initial analysis runs (engine/agents/loop/one_plan.py): decided once, before
        the first request (the stable prompt and the pending extraction depend on it). False with the setting off.
        """
        if self._one_plan_decided is None:
            agent = getattr(getattr(self._services, "settings", None), "agent", None)
            self._one_plan_decided = bool(getattr(agent, "one_plan_per_turn", False)) and self._needs_initial_analysis()
        return self._one_plan_decided

    async def _initial_analysis(self) -> None:
        """
        One call without tools: the model writes analysis and plan before acting. One plan per turn (one_plan.py): the
        same call also lists the requirements that prepare_requirements left to it.
        """
        from engine.agents.loop import one_plan

        model = self._config.model
        parts = await self._prompt_parts()
        # Architect -> editor (opt-in, engine/agents/strategy/architect_editor.py): the architect describes the change instead
        architect_plan = getattr(self, "architect_plan", None)
        pending = self._one_plan if architect_plan is None else None
        if self._one_plan is not None and pending is None:
            # the architect's request is its own: the requirements stay a question of their own, as before
            deferred, self._one_plan = self._one_plan, None
            await self._extract_requirements(deferred.request, self._early_query, deferred.plan)
        structured = False
        if pending is not None:
            structured = one_plan.accepts_format(self._services.ollama.chat_stream)
            request = one_plan.request_text(pending.plan, self.intent_enabled(), structured)
            extra_tokens = estimate_text_tokens(request) + one_plan.PREDICT
        else:
            if architect_plan is not None:
                from engine.agents.strategy.architect_editor import ARCHITECT_REQUEST
            request = ARCHITECT_REQUEST if architect_plan is not None else analysis_request(self)
            extra_tokens = 300
        # Same context, window and note as the following steps: no reload of the model, and the first step
        # extends this prompt minus the request (the analysis is appended as a step note)
        options, messages = await self._step_messages(parts, self._turn_note_for(parts), extra_tokens=extra_tokens)
        messages.append({"role": "user", "content": request})
        # Separate planner (optional, agent.planner_model): a reasoning model writes the analysis
        planner_name = self._services.settings.agent.planner_model or model.name
        if architect_plan is not None:
            planner = architect_plan.architect if architect_plan.architect.name != model.name else model
        else:
            planner = await self._services.models.get(planner_name) if planner_name != model.name else model
        if planner is None:
            planner = model
        await self._ctx.status(msg("Analysing the problem before acting with {model}", model=planner.name)
                               if planner is not model else msg("Analysing the problem before acting"))
        text, final, started = "", {}, time.monotonic()
        try:
            if planner is model:
                # Same request shape as the steps (tool definitions, think, num_ctx): the analysis is a pure
                # extension of the prompt of step 1, so the backend reuses its cached prefix
                tools, think = self._tool_schemas(), self._analysis_think()
            else:
                tools, think = None, planner.has_thinking
            planner_options = {**options, "num_predict": 1200 if think else 400}
            if pending is not None:
                planner_options["num_predict"] = one_plan.PREDICT_THINKING if think else one_plan.PREDICT
            if architect_plan is not None:
                from engine.agents.strategy.architect_editor import ARCHITECT_PREDICT, ARCHITECT_PREDICT_THINKING
                planner_options["num_predict"] = ARCHITECT_PREDICT_THINKING if think else ARCHITECT_PREDICT
            answer_format = {"format": one_plan.schema(self.intent_enabled())} if structured else {}
            stream = self._services.ollama.chat_stream(planner.name, messages, tools=tools, think=think,
                                                       options=planner_options, **answer_format)
            reasoning = ""
            async with aclosing(stream):
                async for chunk in stream:
                    piece = (chunk.get("message") or {}).get("content") or ""
                    text += piece
                    reasoning += (chunk.get("message") or {}).get("thinking") or ""
                    if piece and self._config.stream_to_user and not structured:
                        await self._ctx.emit(stream_events.thinking(piece))     # visible as reasoning (JSON: once parsed)
                    if chunk.get("done"):
                        final = chunk
            if not text.strip() and reasoning.strip():
                text = reasoning[-2500:]                 # the thinking used the whole budget: it is the analysis
            self.prompt_tokens += int(final.get("prompt_eval_count") or 0)
            self.output_tokens += int(final.get("eval_count") or 0)
            # the tokens with their writing time, or the turn's tokens/s is inflated (review 2026-10-29)
            self.eval_seconds = getattr(self, "eval_seconds", 0.0) + (final.get("eval_duration") or 0) / 1e9
            self._trace.record_call(model=planner.name, options=planner_options, messages=messages, tools=tools,
                                    think=think, final=final, content=text, wall_s=time.monotonic() - started,
                                    kind="analysis")
        except Exception as exc:                                                # the analysis is a help, not a requirement
            logger.warning("Initial analysis failed: %s", exc)
        if architect_plan is not None:
            from engine.agents.strategy.architect_editor import MAX_PLAN_CHARS, hand_to_editor
            self._analysis = text.strip()[:MAX_PLAN_CHARS]
            if self._analysis:
                self.add_note(analysis_note(self._analysis))
                await hand_to_editor(self, architect_plan)   # the editor runs every step from here
            else:
                self.architect_plan = None                   # nothing written: the turn goes on as before
            return
        if pending is not None:
            text = await self._finish_one_plan(pending, text, structured)
        self._analysis = text.strip()[:2500]
        if self._analysis:
            self.add_note(analysis_note(self._analysis))

    async def _finish_one_plan(self, pending, text: str, structured: bool) -> str:
        """
        The merged answer (one_plan.py): its requirements part goes through the extraction parser as a canned answer
        (the deterministic split when the model listed nothing: never a second call), then the checklist note, the
        acceptance-first note and the live card follow as prepare_requirements would have done. Returns the analysis.
        """
        from engine.agents.loop import one_plan

        self._one_plan = None
        answer = one_plan.parse_answer(text)

        async def canned(prompt: str, max_answer_tokens: int = 0) -> str:
            return answer.requirements

        await self._extract_requirements(pending.request, canned if answer.requirements else None, pending.plan)
        if self.requirements and self._config.stream_to_user:
            try:
                from engine.core.ids import new_id
                await self._ctx.emit(stream_events.attachment(self.requirements.card(f"requirements-{new_id()}")))
            except Exception as exc:                                            # the panel is a help, not the checklist
                logger.warning("Requirements card not shown: %s", exc)
        self._trace.event("one_plan", f"analysis and requirements in one call ({'JSON' if answer.structured else 'text'} "
                                      f"answer; requirements from the {getattr(self.requirements, 'source', 'none')})",
                          problem=False)
        if structured and answer.analysis and self._config.stream_to_user:
            await self._ctx.emit(stream_events.thinking(answer.analysis))       # the analysis, visible as reasoning
        return answer.analysis

    async def prepare_requirements(self, request_text: str, plan: bool = False) -> None:
        """
        Requirements checklist of the turn (engine/agents/modes/requirements.py), before the first step: appended as a step
        note right after the request of the turn. Long requests: one side question to the resident model.
        agent.intent_contract: the same question also gives the model part of the Intent Contract (one note).
        """
        from engine.agents.modes.requirements import wants_model_extraction

        self._request_text = self._request_text or request_text or ""     # goal of the recitation (recitation.py)
        if self.requirements is not None:
            return
        # agent.requirements_model_extraction: multi-line / bulleted requests are listed by the model whatever their length
        model_lines = bool(self._agent_setting("requirements_model_extraction", False))
        from engine.llm.catalogue.model_profile import on_for_size   # agent.coding_direct_start: no call (small)
        direct = on_for_size(getattr(self._services.settings, "agent", None), "coding_direct_start", self._config.model)
        ask = (self._early_query if self._config.model.has_tools and wants_model_extraction(request_text, model_lines)
               and not direct else None)
        from engine.agents.strategy import pre_step_budget
        if pre_step_budget.active(self):                 # agent.pre_step_budget_share: deterministic work first
            await self._prepare_code_context(request_text)
            ask = ask if ask is not None and pre_step_budget.allows_model(self, "requirements") else None
            await self._extract_requirements(request_text, ask, plan)
            return
        if ask is not None and self._one_plan_active():
            # agent.one_plan_per_turn: the analysis call lists the requirements too (one_plan.py, _initial_analysis);
            # the pre-fetch and the localization below do not need the checklist
            from engine.agents.loop.one_plan import Deferred
            self._one_plan = Deferred(request_text, plan)
        else:
            if ask is not None:
                await self._ctx.status(msg("Listing the requirements of the request"))
            await self._extract_requirements(request_text, ask, plan)
        await self._prepare_code_context(request_text)

    async def _prepare_code_context(self, request_text: str) -> None:
        """The failing tests named in the request, then the localization."""
        from engine.coding.analysis import failing_test_prefetch
        from engine.coding.analysis.localization import prepare_turn as localize_turn
        output = await failing_test_prefetch.prepare(self, request_text)   # agent.failing_test_prefetch: on (else "")
        await localize_turn(self, request_text,                  # bug / feature: where to start (+ reproduction test)
                            extra_texts=[output] if output else None)
        from engine.coding.assist import test_evidence           # agent.test_evidence (off): what the code returns
        await test_evidence.prepare(self, request_text)

    async def _extract_requirements(self, request_text: str, ask, plan: bool) -> None:
        """
        The checklist of the request (the model's answer through `ask`, deterministic without it) and, with
        agent.intent_contract, the Intent Contract from the same answer; then their note (appended: the note of the turn
        is already fixed) and, in a feature / bug turn, the acceptance-tests-first note.
        """
        from engine.agents.modes.requirements import extract_requirements
        from engine.agents.reasoning import turn as reasoning_turn

        model_lines = bool(self._agent_setting("requirements_model_extraction", False))
        contract_fields = {} if self.intent_enabled() else None
        extra = {} if contract_fields is None else {   # agent.readings: a READING line; reasoning.problem_structure on a
            "contract_fields": contract_fields, "readings": bool(self._agent_setting("readings", False)),
            **reasoning_turn.asks(self, request_text)}  # hard turn: STRUCTURE (and RULE) lines (engine/agents/reasoning)
        try:
            self.requirements = await extract_requirements(request_text, ask, plan=plan, model_lines=model_lines, **extra)
        except Exception as exc:                                  # a help, never a reason to fail the turn
            logger.warning("Requirements not extracted: %s", exc)
        if contract_fields is not None:
            await self._build_intent_async(request_text, coding=True, model_fields=contract_fields)
            await reasoning_turn.after_contract_async(self, contract_fields)   # the structure checked (when asked)
        self._note_requirements()
        if self.requirements and self.verification is not None:
            from engine.coding.verification.loop_hooks import acceptance_first
            acceptance_first(self, request_text)

    async def prepare_lean(self, request_text: str) -> None:
        """
        Lean harness profile (engine/agents/strategy/harness_profile.py), before the first step: context prepared by code, no
        model call - the failing tests named in the request run once (failure + code on its path as a note), then the
        deterministic localization (no model picks, no spec inference) uses their frames too.
        """
        from engine.coding.analysis import failing_test_prefetch
        from engine.coding.analysis.localization import prepare_turn as localize_turn

        self._request_text = self._request_text or request_text or ""
        output = await failing_test_prefetch.prepare(self, request_text, lean=True)
        await localize_turn(self, request_text, model_picks=False, spec=False, extra_texts=[output] if output else None)
        from engine.coding.assist import test_evidence           # agent.test_evidence (off): what the code returns
        await test_evidence.prepare(self, request_text)

    def intent_enabled(self) -> bool:
        """agent.intent_contract (default on); off = the requirements checklist exactly as before."""
        agent = getattr(getattr(self._services, "settings", None), "agent", None)
        return bool(getattr(agent, "intent_contract", True))

    def prepare_intent(self, request_text: str) -> None:
        """
        Deterministic Intent Contract of a turn without the requirements checklist (non-coding turns, short
        follow-ups): no model call, no end-of-turn checks; its note (when it says something new) is appended once.
        """
        self._request_text = self._request_text or request_text or ""
        if self.intent is not None or not self.intent_enabled():
            return
        self._build_intent(request_text, coding=bool(self._config.coding))
        self._note_requirements()

    async def prepare_intent_async(self, request_text: str) -> None:
        """prepare_intent for the turn (loop_run.py): the file scans and difflib of the resolution in a worker thread
        (review 2026-10-29)."""
        self._request_text = self._request_text or request_text or ""
        if self.intent is not None or not self.intent_enabled():
            return
        await self._build_intent_async(request_text, coding=bool(self._config.coding))
        self._note_requirements()

    def intent_is_autonomous(self) -> bool:
        """Nobody to ask: an autonomous request (automation, benchmark) or a sub-agent (specialist, explorer, reviewer,
        team role, arena attempt: their loops do not stream to the user)."""
        return bool(self.intent_autonomous) or not getattr(self._config, "stream_to_user", True)

    def _build_contract(self, request_text: str, coding: bool, model_fields: dict | None) -> bool:
        try:
            from engine.agents.intent import build_contract
            self.intent = build_contract(request_text, requirements=self.requirements, model_fields=model_fields,
                                         previous=self.previous_intent, coding=coding,
                                         autonomous=self.intent_is_autonomous())
            return True
        except Exception as exc:                                  # a help, never a reason to fail the turn
            logger.warning("Intent contract not built: %s", exc)
            self.intent = None
            return False

    def _build_intent(self, request_text: str, coding: bool, model_fields: dict | None = None) -> None:
        if not self._build_contract(request_text, coding, model_fields):
            return
        try:
            inputs = self._intent_inputs(coding)
            self._clarify_intent(request_text, inputs, _resolve_intent(request_text, coding, inputs))
        except Exception as exc:                                  # the contract stays as the detectors built it
            logger.warning("Names and references of the request not resolved: %s", exc)

    async def _build_intent_async(self, request_text: str, coding: bool, model_fields: dict | None = None) -> None:
        """_build_intent with the resolution (project file scans, difflib over up to 20000 indexed names, the index
        queries: thread-safe, repo_index/index.py) off the event loop (review 2026-10-29)."""
        if not self._build_contract(request_text, coding, model_fields):
            return
        try:
            inputs = self._intent_inputs(coding)
            resolution = await asyncio.to_thread(_resolve_intent, request_text, coding, inputs)
            self._clarify_intent(request_text, inputs, resolution)
        except Exception as exc:                                  # the contract stays as the detectors built it
            logger.warning("Names and references of the request not resolved: %s", exc)

    def _intent_inputs(self, coding: bool) -> dict:
        """What the resolution needs from the loop (on the loop thread): project root, recent chat, open editor."""
        context = self._ctx
        recent, attachments = self._recent_chat()
        editor = None
        if not getattr(context, "restricted", False):
            store = getattr(self._services, "editor", None)
            editor = store.current(getattr(context, "user_id", None)) if store is not None else None
        return {"root": getattr(context, "project_root", None), "recent": recent, "attachments": attachments,
                "earlier": any(m.get("role") in ("user", "assistant") for m in recent), "editor": editor,
                "references": bool(getattr(self._config, "stream_to_user", True)),   # sub-agents: self-contained
                "action": self.intent.action, "coding": coding}

    def _clarify_intent(self, request_text: str, inputs: dict, resolution) -> None:
        """
        Names (P7) and references (P12) of the request resolved before the turn (_resolve_intent), then the
        clarification decision (P8, engine/agents/intent/clarify.py): at most ONE question per task, never when nobody
        can answer. Deterministic.
        """
        from engine.agents.intent import clarify

        contract, recent, earlier, root = self.intent, inputs["recent"], inputs["earlier"], inputs["root"]
        coding = inputs["coding"]
        for ref in resolution.refs:
            if ref not in contract.context_refs:
                contract.context_refs.append(ref)
        slots = clarify.missing_details(request_text, contract.action) if not coding and not earlier else []
        if getattr(self, "clarify_spent", False):      # the stray-message check asked (or its answer): never twice
            contract.clarify_asked = True
        agent = getattr(getattr(self._services, "settings", None), "agent", None)
        recent_text = " ".join(str(m.get("content") or "")[:1000] for m in recent if m.get("role") == "user")
        contract.clarify = clarify.decide(contract, request_text, resolution=resolution, slots=slots,
                                          setting=getattr(agent, "ask_clarification", "auto"),
                                          recent_text=recent_text[-3000:], project_open=root is not None)
        from engine.agents.intent import readings      # agent.readings: a costly reading asks, any other is stated
        readings.decide(contract.reading, contract, getattr(agent, "ask_clarification", "auto"))

    def _recent_chat(self) -> tuple[list[dict], list[dict]]:
        """(recent messages before the request of the turn, attachments of the request); empty without a stored chat."""
        try:
            messages = chat_messages(self._services, self._ctx.conversation_id)
        except Exception:
            return [], []
        last_user = next((i for i in range(len(messages) - 1, -1, -1) if messages[i].get("role") == "user"), None)
        if last_user is None:
            return messages[-12:], []
        return messages[:last_user][-12:], list(messages[last_user].get("attachments") or [])

    def _intent_budget(self) -> int:
        """Token cap of the Intent section, scaled to the context window of the model."""
        from engine.agents.intent import note_budget
        try:
            return note_budget(self._services.context_builder.context_window(self._config.model))
        except Exception:
            return note_budget(None)

    async def _early_query(self, request: str, max_answer_tokens: int = 400) -> str:
        """
        side_query before the first step: same prompt prefix as the steps (system prompt, history, note, tools).
        It is usually the first request of the turn: the note of the turn is fixed here.
        """
        model = self._config.model
        parts = await self._prompt_parts()
        options, messages = await self._step_messages(parts, self._turn_note_for(parts),
                                                      extra_tokens=estimate_text_tokens(request) + max_answer_tokens)
        messages.append({"role": "user", "content": request})
        think = self._analysis_think()                   # requirements / analysis: thinking pays off here
        options = {**options, "num_predict": max_answer_tokens * (3 if think else 1)}
        reply = await self._services.ollama.chat(model.name, messages, tools=self._tool_schemas(), think=think,
                                                 options=options)
        return reply.get("content") or ""

    def add_note(self, text: str) -> None:
        """
        Adds a system note to the next request (e.g. outcome of the verification). It is not a chat message: the
        transcript keeps it after the last message when the next request is built (_flush_notes), so every later
        request renders it in the same place (prefix of the prompt cache unchanged).
        """
        self._pending_notes.append(dialect_hooks.rewrite(self, text))   # a tool dialect: its tool names

    def _note_requirements(self) -> None:
        """
        The requirements checklist, once per turn, as a note before any other pending one. With an Intent Contract
        it is the same note: the checklist as before, then the Intent section (when it says something new).
        """
        intent = self.intent
        if self._requirements_noted or not (self.requirements or intent is not None):
            return
        self._requirements_noted = True
        if intent is not None:
            intent.requirements = self.requirements           # composed (also when restored or set directly)
            note = intent.note(self._intent_budget())
        else:
            note = self.requirements.note()
        if note:
            self._pending_notes.insert(0, note)

    def _flush_notes(self) -> None:
        """Pending notes -> transcript (kept for good). Transcripts without step notes get them once (fallback)."""
        self._note_requirements()                    # also when the checklist was set directly (resume, tests)
        keep = getattr(self._transcript, "add_step_note", None)
        if keep is None or not self._pending_notes:
            return
        notes, self._pending_notes = self._pending_notes, []
        from engine.coding.assist import prompt_diet
        for note in prompt_diet.notes(self, notes):  # agent.prompt_diet (off: as they are): kept as they will be sent
            keep(note)


def _resolve_intent(request_text: str, coding: bool, inputs: dict):
    """P7 names and P12 references of the request (engine/agents/intent/resolve.py): file scans, the repository index
    and difflib, no loop state, so it may run in a worker thread (review 2026-10-29)."""
    from engine.agents.intent.resolve import ReferenceContext, Resolution, _index_of, check_names, resolve_references

    root = inputs["root"]
    index = _index_of(root) if root is not None else None
    resolution = Resolution()
    if coding and root is not None:
        resolution.extend(check_names(request_text, root, index=index))
    if inputs["references"]:
        resolution.extend(resolve_references(request_text, ReferenceContext(
            editor=inputs["editor"], recent=inputs["recent"], attachments=inputs["attachments"], project_root=root,
            index=index, action=inputs["action"], has_earlier_chat=inputs["earlier"])))
    return resolution
