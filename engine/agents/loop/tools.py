"""
Tool execution of the agentic loop (mixin of AgentLoop): sequential or bounded-parallel runs of the calls of one answer,
permissions and restrictions, side-effect bookkeeping for crash-resume, external content marking, and the bookkeeping,
attachments and transcript result of every call."""

from __future__ import annotations

import asyncio
import logging
import sys
import time

from engine.agents.loop import (call_ceiling, chat_budget, mandate_check, mode_check, net_guard, online_use, parallel_calls,
                                 receipt_check, result_checks, rule_check, search_guard, term_spelling)
from engine.agents.away import turn as away_turn
from engine.agents.modes.edits import is_file_change
from engine.agents.loop.common import PARALLEL_EXCLUDED_TOOLS
from engine.agents.modes.plan_mode import PLAN_MODE_REFUSAL
from engine.agents.loop.argument_check import argument_refusal, checked_result, enabled_by_name, prepare_arguments
from engine.tools.framework.arguments import INVALID_ARGUMENTS_KEY
from engine.core import stream_events
from engine.core.platform import agents_block, net_activity, net_block
from engine.core.platform.processes import ProcessScope
from engine.core.ids import new_id
from engine.security.privacy.sensitive import tool_gate
from engine.security.permissions import denial_memory
from engine.security.permissions.away_hold import HELD
from engine.security.permissions.permission_manager import RULE_ALLOW
from engine.security.permissions.permission_rules import ASK, DENY
from engine.tools.framework.access_guard import check_restricted_call
from engine.tools.framework.base import ERROR_INVALID_INPUT, ERROR_PROTOCOL, ToolResult, plan_mode_allows

from engine.agents.loop.tool_bookkeeping import LONG_OUTPUTS_FOLDER, ToolBookkeepingMixin  # noqa: F401 (re-exported)
from engine.agents.loop.tool_hooks import ToolHooksMixin

logger = logging.getLogger(__name__)

# A permission dialog nobody answered within its time (permission_manager settles it "expired"): not a refusal, and
# never a reason to reach the same result another way (denial_memory.py holds the texts)
UNANSWERED_PERMISSION = denial_memory.UNANSWERED_PERMISSION
DENIED_PERMISSION = denial_memory.DENIED_PERMISSION
UNANSWERED_INSTALL = ("the permission dialog for the package install ({packages}) was NOT answered (the person may be "
                      "away): nothing was installed. It is not a refusal: do not repeat the install now, nor get the "
                      "program another way (another package manager, a download, a script); do only what does not "
                      "need it, and in your final answer say which package is missing, why it is needed and the "
                      "command to install it, or ask the person to allow it.")
# A package install that was not approved (agent.confirm_installs: the user's explicit OK every time; unattended runs
# have nobody to give it)
INSTALL_REFUSAL = (
    "the package install ({packages}) was NOT approved. Installing programs or libraries always needs the user's "
    "explicit OK in the permission dialog, and in an unattended run (automation, scheduled task, remote channel) nobody "
    "can give it. Do not retry it or work around it (another package manager, a download, a script): tell the user "
    "which package is missing, why it is needed and the command to install it themselves, or use what is installed.")

# The WEB button is red for this turn's user (engine/core/platform/net_block.py): the tools that reach the Internet
# (web search, fetch, weather, deep research; every MCP tool, whose server may go online by itself) are refused
NET_GROUPS = ("web", "mcp")
NET_BLOCKED = (
    "{tool} refused: it needs the Internet, and the user has blocked CarlEgid's Internet access with the WEB button "
    "(it is red). This is not an error: do not retry it or look for another way online. Tell the user plainly, in "
    "their language, that this needs the Internet, that their access is blocked, and that pressing the red WEB button "
    "(top bar) unblocks it; then give what you can without the Internet (what is on this computer), saying so.")
# In the turn note of a blocked user (the Internet tools are not offered: the model must know why, and say it)
NET_BLOCKED_TURN_NOTE = (
    "Internet blocked: the user has blocked CarlEgid's Internet access with the WEB button (it is red), so no tool "
    "here can go online. If answering needs the Internet (a search, a web page, the weather, news, a download, an "
    "online service), do not guess and do not pretend you looked: tell the user, in their language, that it needs the "
    "Internet, that their access is blocked, and that pressing the red WEB button in the top bar unblocks it; then "
    "answer with what you know or what is on this computer, saying it was not checked online.")


class ToolExecutionMixin(ToolHooksMixin, ToolBookkeepingMixin):
    """Execution and bookkeeping of the tool calls (state in AgentLoop.__init__)."""

    # ------------------------------------------------------------------ #
    # Tool execution
    # ------------------------------------------------------------------ #

    async def _execute_tool_calls(self, calls: list[dict]) -> None:
        """
        Runs the calls of one model answer in the groups of engine/agents/loop/parallel_calls.py: the read-only calls
        free of dialogs together, with agent.parallel_writes also the dialog-free edits of different files; commands,
        dialogs and edits of the same or an unknown file one at a time. Results, events and transcript keep the
        model's order.
        """
        self._coerce_call_arguments(calls)
        try:
            if self.verification is not None:            # baseline before the first edit, tests after a batch of edits
                from engine.coding.verification.loop_hooks import before_tool_calls
                await before_tool_calls(self, calls)
            limit = parallel_calls.parallel_limit(self._services.settings)
            groups = ([[call] for call in calls] if len(calls) < 2 or limit < 2 or self._tool_hooks_present()
                      else parallel_calls.plan_groups(self, calls, limit))   # hooks may ask: one call at a time
            for group in groups:
                if len(group) > 1:
                    await self._execute_parallel(group, limit)
                else:
                    await self._execute_tool_call(group[0])
        except asyncio.CancelledError:
            self._answer_interrupted(calls)              # Stop during call k of N: k..N all get their result
            raise

    def _coerce_call_arguments(self, calls: list[dict]) -> None:
        """
        The one argument check (engine/agents/loop/argument_check.py over engine/tools/framework/arguments.py) before
        anything reads the arguments: normalised to the schema ("12" -> 12, "a" -> ["a"]) in a NEW dictionary (the
        history keeps the model's own: prompt cache); in strict mode the violations refuse the call when it runs.
        """
        prepare_arguments(self, calls)
        if getattr(self, "written_for", None) is not None:   # SG-10: the "Written for" line never inside a piece
            from engine.agents.loop.written_for_line import strip_calls
            strip_calls(self, calls)

    def _answer_interrupted(self, calls: list[dict]) -> None:
        """Every saved tool call must have its result: the calls without one are closed as interrupted."""
        for call in calls:
            if call["id"] not in self._answered_calls:
                self._answered_calls.add(call["id"])
                self._transcript.add_tool_result(call, "ERROR: interrupted by the user", [], ok=False)

    def _always_confirm(self, tool, call: dict) -> bool:
        """Tool.always_confirm (outward tools, hardware actions: D64); a tool object without it falls back to outward."""
        check = getattr(tool, "always_confirm", None)
        return bool(check(call["arguments"], self._ctx)) if callable(check) else bool(getattr(tool, "outward", False))

    def _runs_without_dialog(self, call: dict, writes: bool = False) -> bool:
        """
        True when the call is read-only (writes: or not) and would run without asking anything (conservative: unsure
        = False).
        """
        tool = self._tools.get(call["name"])
        if (tool is None or not (tool.read_only or writes or getattr(tool, "concurrent_read", False))
                or tool.name in PARALLEL_EXCLUDED_TOOLS
                or INVALID_ARGUMENTS_KEY in call["arguments"]):
            return False
        try:
            caution = self._services.guard.for_conversation(self._ctx.conversation_id).decision_for(
                tool.name, tool.group, call["arguments"], self._user_urls())
            force_ask = caution.force_ask or tool.requires_confirmation(call["arguments"], self._ctx)
            # The same reasons _run_tool_safely asks ALWAYS: outward tools, an exact repeat of an interrupted turn's
            # action, a call sending data off this computer from a confidential chat
            if (caution.always_ask or self._always_confirm(tool, call) or self._repeats_completed_action(call)
                    or self._repeats_unknown_action(call) or mandate_check.finding(self, tool, call) is not None):
                return False                                 # mandate_check: a target only a tool result named (SEC-16a)
            refusal, confidential = tool_gate(tool, call["arguments"], self._ctx)
            if refusal:
                return True                                  # refused without asking
            if confidential:
                return False
            ruled = rule_check.decision_for(self, tool, call["arguments"])   # the user's allow / ask / deny rules
            if (settled := rule_check.runs_without_dialog(ruled)) is not None:
                return settled
            path_rules = getattr(self._services, "path_rules", None)
            decision = path_rules.evaluate(tool, call["arguments"], self._ctx) if path_rules else None
            action = getattr(decision, "action", None)
            if action == "deny":
                return True                                  # refused without asking
            if action == "ask":
                return False
            if (action == "allow" or (action is None and ruled is not None)) and not force_ask:
                return True                                  # a path rule's or a permission rule's allow
            permissions = self._services.permissions
            return ((permissions.policy_for(tool.name) == "auto" and not force_ask)
                    or permissions.has_full_access(self._ctx.conversation_id))
        except Exception as exc:                                 # any doubt: the normal sequential path
            logger.debug("Parallel check failed for %s: %s", call["name"], exc)
            return False

    async def _execute_parallel(self, calls: list[dict], limit: int) -> None:
        """The calls of one group run together (at most `limit` at a time); each gets its start/end events, in order."""
        for call in calls:
            await self._announce_call(call)
        semaphore = asyncio.Semaphore(limit)

        async def bounded(call: dict) -> tuple[ToolResult, bool]:
            async with semaphore:
                return await self._run_tool_safely(call)

        tasks = [asyncio.ensure_future(bounded(call)) for call in calls]
        try:
            outcomes = await asyncio.gather(*tasks, return_exceptions=True)
        except asyncio.CancelledError:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            self._answer_interrupted(calls)                  # every saved tool call must have its result
            raise
        for call, outcome in zip(calls, outcomes):
            if isinstance(outcome, asyncio.CancelledError):
                raise outcome
            if isinstance(outcome, BaseException):
                outcome = (ToolResult.failure(f"{type(outcome).__name__}: {outcome}"), False)
            await self._finish_call(call, *outcome)

    def _public_arguments(self, call: dict) -> dict:
        """The arguments as they may be shown, logged and stored (secrets typed for the user are masked)."""
        tool = self._tools.get(call["name"]) or self._hidden_tools.get(call["name"])
        try:
            redacted = tool.redact_arguments(call["arguments"], self._ctx) if tool is not None else None
        except Exception as exc:                           # a broken hook must not stop the agent: hide the values
            logger.warning("Arguments of %s not redacted: %s", call["name"], exc)
            redacted = {key: "••••••" for key in (call.get("arguments") or {})}
        return call["arguments"] if redacted is None else redacted

    def _user_urls(self) -> list[str]:
        """The links the user wrote in this turn's request (the Intent Contract's; none when it is off)."""
        return list(getattr(getattr(self, "intent", None), "urls", None) or ())

    async def _announce_call(self, call: dict) -> None:
        self._call_started[call["id"]] = time.monotonic()
        if getattr(self, "intent", None) is not None:   # the user's links read first (engine/agents/intent/links.py)
            from engine.agents.intent.links import observe_call as observe_user_links
            observe_user_links(self, call)
        if self.task_recorder is not None:
            self.task_recorder.tool_started(call)
        await self._ctx.emit(stream_events.StreamEvent("tool_call", {
            "call_id": call["id"], "name": call["name"], "arguments": self._public_arguments(call), "agent": self._config.agent_label}))

    async def _execute_tool_call(self, call: dict) -> None:
        await self._announce_call(call)
        try:
            result, denied = await self._run_tool_safely(call)
        except asyncio.CancelledError:
            self._answer_interrupted([call])             # every saved tool call must have its result, even if interrupted
            raise
        await self._finish_call(call, result, denied)

    async def _finish_call(self, call: dict, result: ToolResult, denied: bool) -> None:
        """Bookkeeping, attachments, transcript and the end event of one call (always in the order of the calls)."""
        emit = self._ctx.emit
        result_checks.read_back(self, call, result)      # the files it says it made (loop/result_checks.py)
        await receipt_check.after_call(self, call, result)   # the effects it declares, probed (loop/receipt_check.py)
        result_checks.after_call(self, call, result, denied)
        if getattr(self, "intent", None) is not None and call["name"] == "web_search":
            from engine.agents.intent.links import remind_after
            remind_after(self, call, result)             # searched before reading the user's links: one reminder
        edited = is_file_change(call["name"], result)
        if edited:
            await self._after_edit_hooks(call, result)
        from engine.coding.verification.loop_hooks import mask_tool_output
        mask_tool_output(result)                         # secrets never shown / stored / given back (any chat)
        search_guard.after_call(self, call, result, denied)   # results and pages of a chat turn (loop/search_guard.py)
        self.tool_outputs.append(result.output)
        self.tool_log.append((call["name"], result.ok))
        from engine.agents.loop import edit_claims
        edit_claims.observe(self, call, result, denied)
        from engine.coding.assist import decode_diet
        decode_diet.after_call(self, call, result, denied)   # agent.decode_diet (off): the note on a bloated edit
        if edited:
            self.edit_log_indexes.add(len(self.tool_log) - 1)   # read by the review evidence (evidence_port.py)
        if result.enable_tools:          # find_tools (in a turn fitted to a small context: what was enabled, swapped, left off)
            result.output = self._enable_tools(result.enable_tools, result.output)
        if call["name"] == "run_python" and result.ok:
            self.successful_scripts.append(call["arguments"])
        self._record_audit(call, result, denied)
        started = self._call_started.pop(call["id"], None)
        self._trace.tool(call["name"], self._public_arguments(call), result.ok, None if started is None else time.monotonic() - started,
                         len(result.output or ""), denied)
        if self.task_recorder is not None:
            # the tool that ran (a hidden one too): its side effect is recorded as done, as its start was
            self.task_recorder.tool_finished(call, result, denied,
                                             self._tools.get(call["name"]) or self._hidden_tools.get(call["name"]))
        # A permission the user denied is not a failed attempt: it must not count towards "change strategy"
        # notes or strategy resets (the model is already told not to retry and to propose an alternative)
        if not denied:
            self._track_failures(call["name"], result)
            self._record_edit_outcome(call["name"], result)
        progress_before = self._step_progress             # a probe gives it back (coding/probe_scripts.py after_call)
        self._record_progress(call, result)
        self._track_code_changes(call, result, denied)
        self._track_lessons(call, result)
        if self.attempts is not None and not denied:
            self.attempts.observe(call, result)          # attempts log: persistent errors, back-and-forth edits
            self._observe_state()                        # best state of the turn (restored at a strategy reset)
        if getattr(self, "impasse", None) is not None:   # agent.impasse_rule: three identical failures (off: None)
            from engine.agents.loop import impasse_hooks
            impasse_hooks.observe(self, call, result, denied)
        if self.verification is not None:                # edits, test/build/lint runs -> evidence of the turn
            from engine.coding.verification.command_changes import observe_call
            await observe_call(self, call, result)
        probes = getattr(self, "probes", None)          # absent where the loop is not built (mcp DirectCall)
        if probes is not None and not denied:            # print-only debug scripts: nudge, never progress (probe_scripts.py)
            probes.after_call(self, call, edited, progress_before)
        steer = getattr(self, "notebook_steer", None)
        if steer is not None:                            # a CodiCEBook turn: scripts instead of cells (notebook_turn.py)
            steer.after_call(self, call, result, denied)
        procedure = getattr(self, "procedure", None)
        if procedure is not None and not denied:         # the gates' counters (coding/strategies/procedure_gates.py)
            procedure.after_call(call["name"], call.get("arguments") or {}, result.ok, result.output or "", edited)
        if edited and getattr(self, "sequential_parts", None) is not None:   # harness plan, one file at a time
            from engine.agents.strategy.sequential_parts import observe as parts_observe
            parts_observe(self, call, result)
        domain_turn = getattr(self, "domain_turn", None)
        if domain_turn is not None and not denied:       # scientific turn: scripts recorded, result checks (opt-in)
            note = domain_turn.observe(call["name"], call.get("arguments") or {}, result.output, result.ok)
            if note:
                self.add_note(note)
                self._trace.event("domain_check", note.split(":", 1)[-1][:120], problem=False)
        if self._config.coding and self._ctx.project_root is not None:   # folder instructions, "check the API" note
            from engine.coding.turn.project_knowledge import observe_call_async
            await observe_call_async(self, call, result)       # file walk in a thread (review 2026-10-29)
        if self.debug is not None and self.debug.active:  # debugging stages (may add the todo card to result.cards)
            from engine.agents.modes import debug_experiments
            from engine.agents.modes.debug_mode import observe as debug_observe
            fixed_before = set(self.debug.protocol.fixed_files)
            debug_observe(self, call, result)
            debug_experiments.observe(self, call, result, fixed_before)   # agent.debug_experiment_gate (off: nothing)
        if getattr(self, "task_ledger", None) is not None:   # agent.task_ledger: what the loop observed, kept
            from engine.agents.loop.task_ledger_hooks import observe as ledger_observe
            ledger_observe(self, call, result)
        if self.localization is not None:                # the localization card is saved with the first tool result
            from engine.coding.analysis.localization import observe as localization_observe
            localization_observe(self, call, result)
        if self.assist is not None:                      # API card, call sites, constraints, "Next step:" line
            from engine.coding.assist.loop_hooks import after_tool as assist_after_tool
            await assist_after_tool(self, call, result, denied)

        from engine.agents.loop import made_files, self_correction, visual_check
        await visual_check.after_call(self, call, result)   # a picture the turn made, looked at (agent.visual_check)
        made_files.after_call(self, call, result)           # other files: told only once read (agent.made_files_note)
        self_correction.after_call(self, call, result)      # an earlier answer this result contradicts (SG-6)
        desk_notes = sys.modules.get("engine.tools.desktop.app_context")   # DESK-13: a desktop target's notes
        for note in desk_notes.take(self._ctx.conversation_id) if desk_notes is not None else ():
            self.add_note(note)                            # this turn only: dropped at its end (cleanup.py)
        attachments = []
        for path in result.files:
            if path.exists() and path.is_file():
                info = self._services.files.register(self._ctx.conversation_id, path, origin="generated")
                attachments.append(info)
                self.produced_files.append(info)
                await emit(stream_events.attachment(info))
        attachments.extend(result.images or [])          # what the model sees with the result (sent as its images)
        if result.end_turn:                             # the question that closes the run (delegation reads it)
            self.question = {"text": result.end_text or result.output, "choices": list(result.choices or []),
                             "previews": list(result.choice_previews) if result.choice_previews else None,
                             "questions": list(result.choice_questions) if result.choice_questions else None}
        if (result.choices or result.choice_questions) and not (result.end_turn and getattr(self, "forward_question", False)):
            # Answer options (ask_user): buttons in the chat, saved as a special attachment. A delegated run's
            # question goes to the main turn with its options (delegation tool): the card is shown there, once
            choices = {"id": new_id(), "kind": "choices", "name": "options", "options": list(result.choices or [])}
            if result.choice_previews:                   # agent.ask_user_previews: a snippet under each button
                choices["previews"] = list(result.choice_previews)
            if result.choice_questions:                  # recommended option, descriptions, multi-select, more questions
                choices["questions"] = list(result.choice_questions)
            attachments.append(choices)
            await emit(stream_events.attachment(choices))
        for card in result.cards or []:
            # Interactive cards (e.g. Arena): saved as special attachments, so they reappear when the chat is reloaded
            attachments.append(card)
            await emit(stream_events.attachment(card))
        if result.end_turn:
            self._end_turn_text = result.end_text or result.output
            self._notify_question(call, result)          # Notification hooks: a question waits for the user
        if result.preview:
            # The preview is saved as a special attachment: it reopens even when the chat is reloaded
            attachments.append(result.preview)
            self.produced_previews.append(result.preview)
            await emit(stream_events.StreamEvent("preview", {"preview": result.preview}))

        if call["id"] in self._answered_calls:
            return                                           # already closed as interrupted
        self._answered_calls.add(call["id"])
        self._transcript.add_tool_result(call, result.output, attachments, ok=result.ok)
        await emit(stream_events.StreamEvent("tool_result", {
            "call_id": call["id"], "name": call["name"], "output": result.display_output or result.output, "ok": result.ok,
            "agent": self._config.agent_label, "attachments": attachments,
            **({"blocked": "plan_mode"} if call["id"] in getattr(self, "plan_blocked_calls", ()) else {})}))

    async def _run_tool_safely(self, call: dict) -> tuple[ToolResult, bool]:
        """Runs the tool; returns (result, True if the user denied the permission)."""
        if (searched := search_guard.intercept(self, call)) is not None:     # chat turn: a repeat or past the limit
            return searched, False
        await term_spelling.check(self, call)            # "drag discovery" read by the web as "drug discovery"
        if (refused := result_checks.repeated(self, call)) is not None:      # the same failure again: changes approach
            return refused, False
        tool = self._tools.get(call["name"]) or self._hidden_tools.get(call["name"])
        known_tool = tool or self._services.tools.get(call["name"])
        if known_tool is not None:
            # Project toolbox / "analysis only" preset: checked at every call (sub-agents, hidden tools included)
            policy = self._project_policy()
            refusal = policy.refusal(known_tool) if policy is not None else None
            if refusal:
                return ToolResult.failure(refusal), True
        if (refusal := self._invocation_refusal(call["name"])):   # a /skill or /command with allowed-tools
            return ToolResult.failure(refusal), True
        if self._ctx.plan_mode:
            if known_tool is not None and not plan_mode_allows(known_tool):
                # plan_mode is also set by a read-only request (engine/agents/modes/intent_enforcement.py): its own text
                from engine.agents.modes.intent_enforcement import refusal_for
                refusal = refusal_for(self._ctx, call["name"])
                if refusal is None:                      # the chat's "Plan first" switch: the clients offer to turn it off
                    self.plan_blocked_calls = getattr(self, "plan_blocked_calls", frozenset()) | {call["id"]}
                return ToolResult.failure(refusal or PLAN_MODE_REFUSAL.format(name=call["name"])), True
        if not tool and known_tool is not None and known_tool.group in NET_GROUPS and net_guard.blocked(self):
            return ToolResult.failure(net_guard.refused(self, call, known_tool)), True   # not offered, asked anyway
        if not tool and (call["name"] in getattr(self, "withheld_tools", ())
                         or (tool := enabled_by_name(self, call["name"], known_tool)) is None):   # enable_named_tools
            return ToolResult.failure(f"tool '{call['name']}' not available. Tools: {', '.join(self._tools)}"
                                      f"{_compute_hint(self, call['name'], known_tool)}", ERROR_PROTOCOL), False
        if INVALID_ARGUMENTS_KEY in call["arguments"]:
            return ToolResult.failure(
                f"invalid arguments (malformed JSON): {call['arguments'][INVALID_ARGUMENTS_KEY][:300]}. "
                "Repeat the call with valid JSON arguments (double quotes, no trailing commas).", ERROR_PROTOCOL), False
        refused = argument_refusal(self, tool, call)     # strict: arguments that violate the schema (invalid_input)
        if refused is not None:
            return refused, False
        if tool.group in NET_GROUPS and net_guard.blocked(self):        # the WEB button is red for this user:
            return ToolResult.failure(net_guard.refused(self, call, tool)), True   # refused, and shown to him
        if (refused_agent := agents_block.refusal(tool.name, getattr(self._ctx, "user_id", None))):
            return ToolResult.failure(refused_agent), True           # the Agenti button is red for this user
        ruled = rule_check.decision_for(self, tool, call["arguments"])   # the user's allow / ask / deny rules
        if ruled is not None and ruled.effect == DENY:
            rule_check.note(self, call, rule_check.audit_label(ruled))
            return rule_check.refusal(ruled), True       # absolute: nothing asks, nothing runs
        probes = getattr(self, "probes", None)
        refusal = probes.refuse(self, call) if probes is not None else ""
        if refusal:                                      # probe cap (coding/probe_scripts.py): not run until an edit / test run
            return ToolResult.failure(refusal), True
        steer = getattr(self, "notebook_steer", None)    # a CodiCEBook turn: workspace calls past the cap not run
        refusal = steer.refuse(self, call) if steer is not None else ""
        if refusal:                                      # (artifacts/notebook_turn.py): until the notebook changes
            return ToolResult.failure(refusal), True
        procedure = getattr(self, "procedure", None)     # plan / missing library / untested edits (procedure_gates.py)
        refusal = procedure.refuse(self, call) if procedure is not None else ""
        if refusal:                                      # not run: the model is told what to do first
            return ToolResult.failure(refusal), True
        # before_tool hooks (PreToolUse, tool_hooks.py): before every check below, which then read the arguments a hook
        # may have rewritten; a blocking hook refuses the call with its reason
        blocked = await self._before_tool_hooks(call)
        if blocked:
            return ToolResult.failure(blocked), True
        hook_permission = self._hook_permission(call)    # allow | ask | "" (an "allow" never skips a forced dialog)
        ruled = rule_check.decision_for(self, tool, call["arguments"])   # again: a hook may have rewritten them
        if ruled is not None and ruled.effect == DENY:
            rule_check.note(self, call, rule_check.audit_label(ruled))
            return rule_check.refusal(ruled), True
        # Everything that reads the arguments before the tool runs (restrictions, path rules, the summary of the
        # dialog, requires_confirmation) may meet malformed argument types: that is a tool error the model can fix,
        # never a crashed turn
        from engine.agents.loop import media_duration, sense_consent
        media_duration.fill(self, call)                  # the video length the person asked reaches the tool
        if refusal := sense_consent.refusal(self, call["name"]):    # never the camera / microphone unasked
            return ToolResult.failure(refusal), True
        try:
            refusal = await check_restricted_call(tool, call["arguments"], self._ctx)
            if refusal:
                return ToolResult.failure(refusal), True
            # Defence against instruction injection: after external content the sensitive actions ask for confirmation
            guard = self._services.guard.for_conversation(self._ctx.conversation_id)
            caution = guard.decision_for(tool.name, tool.group, call["arguments"], self._user_urls())
            # Path permission rules of the user (allow / ask / deny on folders): a deny refuses without asking
            path_rules = getattr(self._services, "path_rules", None)
            paths = (await path_rules.check_async(tool, call["arguments"], self._ctx, offer_folder=not caution.always_ask)
                     if path_rules else None)
            # ... and the write scope of a coding turn with an open project (engine/security/permissions/write_scope.py)
            from engine.security.permissions.write_scope import check_write_scope
            coding = bool(getattr(getattr(self, "_config", None), "coding", False))   # no loop config (MCP): not coding
            refusal = (paths and paths.refusal) or await check_write_scope(tool, call["arguments"], self._ctx, paths and paths.impact, coding)
            if refusal:
                return ToolResult.failure(refusal), True
            prepare = getattr(tool, "prepare", None)      # async: what the dialog shows (mcp_web_tools add_mcp_server)
            if callable(prepare) and (refusal := await prepare(call["arguments"], self._ctx)):
                return ToolResult.failure(refusal), True
            summary = tool.permission_summary(call["arguments"])
            force_ask = (tool.requires_confirmation(call["arguments"], self._ctx) or caution.force_ask
                         or hook_permission == "ask")
            # outward tools (git_push, forge_pr) and hardware actions (D64, Tool.always_confirm): always a dialog,
            # full access and "always allow" do not apply
            always_ask = (caution.always_ask or self._repeats_completed_action(call) or self._repeats_unknown_action(call)
                          or self._always_confirm(tool, call))
            warning = caution.warning or self._repeat_warning(call, caution.warning)
            # Confidential chat (engine/security/privacy/sensitive.py): a call sending data off this computer always asks,
            # with the warning naming the category; a network user's turn refuses it
            refusal, confidential = tool_gate(tool, call["arguments"], self._ctx)
            if refusal:
                return ToolResult.failure(refusal), True
            if confidential:
                always_ask = True
                warning = f"{confidential}\n\n{warning}" if warning else confidential
            plan = tool.permission_plan(call["arguments"], self._ctx)   # per-call refinement (e.g. the browser agent)
            if plan is not None and plan.summary:
                summary = plan.summary
            if plan is not None and (plan.always_ask or plan.warning):        # e.g. a changed MCP tool (mcp_pinning)
                always_ask = always_ask or plan.always_ask
                warning = f"{plan.warning}\n\n{warning}" if warning and plan.warning else (plan.warning or warning)
            # SEC-16a: a sensitive target the user did not name but a tool result did asks ALWAYS (mandate_check.py)
            if (found := mandate_check.check(self, tool, call, paths)) is not None:
                always_ask, plan, warning = True, mandate_check.unskipped(plan), mandate_check.warning(found, warning)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("Arguments of %s rejected before the permission check: %s", tool.name, exc)
            return ToolResult.failure(
                f"invalid arguments for {tool.name} ({type(exc).__name__}: {str(exc)[:200]}). Check the type of every "
                "argument against the tool's parameters and repeat the call.", ERROR_INVALID_INPUT), False
        # agent.denial_memory: a call targeting what the user denied earlier in this turn runs nothing and asks nothing
        target_scope = plan.scope if plan is not None else ""
        if (earlier := await denial_memory.refusal_for(tool, call["arguments"], self._ctx, paths and paths.impact,
                                                       target_scope)):
            rule_check.note(self, call, denial_memory.AUDIT_LABEL)
            return ToolResult.failure(earlier), True
        # Summary and warning travel as separate msg() texts, so the interface can translate both
        pending = getattr(self._services.permissions, "pending_installs", None)
        installs = pending(self._ctx.conversation_id, tool.name, call["arguments"]) if callable(pending) else []
        path_action = paths.rule_action if paths else None
        always_ask, warning, rule_action, rule_extra = rule_check.request_options(ruled, always_ask, warning, path_action)
        edit_mode = rule_action is None and mode_check.accepts_edit(self, tool, call["arguments"], paths, ruled)
        if edit_mode:
            rule_action = RULE_ALLOW                     # accept_edits: an in-project edit, as an allow rule
        settled: dict = {}                               # who settles the request (the audit log, S2)
        asked_by_rule = ruled is not None and ruled.effect == ASK      # the dialog every time, never left to the tool
        if plan is not None and plan.skip and not installs and not asked_by_rule and hook_permission != "ask":
            allowed = True                               # the tool says this call needs no dialog (reads its own state)
        else:
            extra = {"scope": plan.scope, "scope_label": plan.scope_label, "scope_kind": plan.scope_kind,
                     "defer_to_tool": plan.confirms_itself and not asked_by_rule} if plan is not None else {}
            if hook_permission == "allow" and not asked_by_rule:
                extra["hook_allow"] = True               # permission_manager._hook_may_allow decides what it may skip
            if (review := mode_check.guardian_for(self, tool, call, paths, ruled, summary)) is not None:
                extra["guardian"] = review                # agent.permission_guardian (off: the request as before)
            asked_at = time.monotonic()
            allowed = await self._services.permissions.request(
                self._ctx.conversation_id, tool.name, call["arguments"], summary, self._dialog_emit,
                force_ask=force_ask, always_ask=always_ask, warning=warning, rule_action=rule_action,
                folder=paths.folder if paths else "", on_folder_grant=paths.grant if paths else None,
                shown_arguments=self._public_arguments(call), extra=mandate_check.extra(found, rule_extra), report=settled,
                **extra)
            mandate_check.settled(self, found, allowed)  # allowed: its targets pass for the rest of the turn
            if "answered" in settled:                        # a dialog was shown: his time, not the chat turn's
                chat_budget.paused(self, time.monotonic() - asked_at)
        label = rule_check.audit_label(ruled, settled.get("by", ""), path_action, edit_mode)
        rule_check.note(self, call, rule_check.with_verdict(self, call, label))   # + agent.action_risk's verdict
        expired = settled.get("by") == "expired"         # nobody answered the dialog within its 10 minutes
        if not allowed and settled.get("by") == "action_risk":   # refused by the action-risk check, no dialog
            from engine.agents.loop import risk_check
            return risk_check.refusal(self, call), True
        if not allowed and settled.get("by") == HELD:    # SG-9: the user is away, the call waits for his return
            return ToolResult.failure(away_turn.HELD_ACTION), True
        if not allowed and settled.get("by") != "stopped":   # denied or unanswered: remembered for the rest of the turn
            await denial_memory.remember(tool, call["arguments"], self._ctx, paths and paths.impact, target_scope, expired)
        if not allowed and installs:
            # live 2026-11-21: an unanswered pytest install was told "NOT approved ... unattended run", retried twice
            text = UNANSWERED_INSTALL if expired else INSTALL_REFUSAL
            return ToolResult.failure(text.format(packages=", ".join(installs[:10]))), True
        if not allowed and expired:
            # live 2026-11-21: reported as "the user DENIED" after its 10 minutes
            return ToolResult.failure(UNANSWERED_PERMISSION), True
        if not allowed:
            return ToolResult.failure(DENIED_PERMISSION), True
        from engine.agents.loop import date_check
        date_check.fix_written(self, call)               # "departure Sunday 31 October" never reaches the file
        await self._before_side_effect(call, tool)
        try:
            # ProcessScope: what a tool starts from its threads is killed, whole trees, when the call stops (processes.py)
            online = online_use.what(tool, call["arguments"], paths.impact if paths else None)   # git, pip, yt-dlp...
            # the WEB button's sockets: a call outside a turn (MCP client, terminal panel) is its user's work too
            # (F150 live 2026-12-01: play_media reached itunes.apple.com over MCP with WEB red)
            with self._long_outputs(tool.name), ProcessScope(), net_activity.tool_use(tool, online), \
                    net_block.acting_unless_marked(getattr(self._ctx, "user_id", None)), net_guard.running(self, tool, call):
                result = checked_result(self, tool, call, await call_ceiling.bounded(self, tool, call))   # L6.1b
            net_guard.after(self, call, result)        # WEB red: a host the run failed to reach, shown to the user
            if not result.ok and (held := away_turn.held_action(self._services, self._ctx.conversation_id, tool.name,
                                                                call["arguments"])):
                result = ToolResult.failure(held)      # SG-9: the tool's own dialog was held for the user's return
            self._mark_external_content(tool, call["arguments"], result, guard)
            note = getattr(self, "_commands_snapshot_note", "")
            if note:                                    # no undo for this turn's commands (project beyond the caps)
                self._commands_snapshot_note = ""
                result.output = f"{result.output}\n{note}" if result.output else note
            await self._after_tool_hooks(call, result)  # after_tool hooks: their report follows the result
            return result, False
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.exception("Error in tool %s", tool.name)
            return ToolResult.failure(f"{type(exc).__name__}: {exc}"), False

    # ------------------------------------------------------------------ #
    # Tool hooks (before_tool / after_tool of engine/coding/workspace/project_hooks.py)
    # ------------------------------------------------------------------ #



# L5 2026-11-11 (minimal profile): a standard deviation asked run_python, absent, then delegated to a coder that could
# not run code either; the math tool computes it. Named when the code runner is missing from this profile.
CODE_RUNNERS = ("run_python", "python_session", "run_shell")
COMPUTE_HINT = (" It is not installed in this profile: for a calculation use the math tool (operation evaluate, the "
                "formula written out, e.g. a standard deviation as sqrt(sum of squared deviations / (n-1))){enable}.")


def _compute_hint(loop: object, name: str, known_tool: object) -> str:
    if name in getattr(loop, "withheld_tools", ()):       # an artifact turn (assistant/artifacts/turn_intent.py)
        return getattr(loop, "withheld_hint", "") or "; this turn makes an ARTIFACT: call artifact_publish(kind, title, content)"
    if name not in CODE_RUNNERS or known_tool is not None or loop._services.tools.get("math") is None:
        return ""
    return COMPUTE_HINT.format(enable="" if "math" in loop._tools else '; enable it first: find_tools "math"')
