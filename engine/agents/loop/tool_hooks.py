"""
The user's hooks inside the agentic loop (a mixin of ToolExecutionMixin, tools.py; the events of
engine/coding/workspace/hook_events.py):

  before_tool   (PreToolUse) before the restrictions and the permission of a call: it may block it, rewrite its
                arguments (updatedInput, accepted only when they still match the tool's input_schema), ask for the
                dialog or allow it (permission_manager.py: an "allow" replaces only a plain "ask" dialog)
  after_tool    (PostToolUse) after the call: its report and feedback follow the result the model reads
  turn_stop / subagent_stop   (Stop / SubagentStop) when the agent is about to give its final answer: a "block"
                makes it go on with the reason as a note, at most agent.stop_hook_continuations times per run
  notification  when a call's permission dialog or an ask_user question waits for the user (approved hooks only,
                never awaited)

additionalContext lines become step notes (AgentLoop.add_note: appended, never an edit of an earlier message);
"continue": false ends the turn with the hook's reason.
"""

from __future__ import annotations

import asyncio
import fnmatch
import json
import logging

from engine.core.i18n import msg
from engine.tools.framework.base import ToolResult

logger = logging.getLogger("engine.agents.loop.tools")

DEFAULT_STOP_CONTINUATIONS = 2
STOP_HOOK_NOTE = ("A stop hook of the project did not let the turn end yet. Its reason:\n{reason}\n"
                  "Deal with it, then give your final answer.")
UPDATED_INPUT_NOTE = "[A before_tool hook changed the arguments of this call to: {arguments}]"


class ToolHooksMixin:
    def _tool_hook_set(self):
        """Project + global hooks of the turn, read again at every call (None = none, or not allowed here)."""
        from engine.coding.workspace.project_hooks import global_hooks_allowed, load_hooks

        if not global_hooks_allowed(self._ctx):
            return None
        try:
            return load_hooks(self._services, self._ctx)
        except Exception as exc:                          # the hooks are a help: never break the turn
            logger.warning("Hooks not loaded: %s", exc)
            return None

    def _tool_hooks_present(self) -> bool:
        """True when before_tool / after_tool hooks exist for this turn's folder."""
        hook_set = self._tool_hook_set()
        if hook_set is None:
            return False
        from engine.coding.workspace.project_hooks import AFTER_TOOL, BEFORE_TOOL
        return bool(hook_set.for_event(BEFORE_TOOL) or hook_set.for_event(AFTER_TOOL))

    def _hook_context(self, lines: list[str], stop: str = "") -> None:
        """The hooks' additionalContext as step notes; their "continue": false ends the turn after this step."""
        for line in lines:
            self.add_note(f"Context from a project hook: {line}")
        if stop and not self._end_turn_text:
            self._end_turn_text = msg("Stopped by a hook: {reason}", reason=stop)

    # ------------------------------------------------------------------ #
    # PreToolUse / PostToolUse
    # ------------------------------------------------------------------ #

    async def _before_tool_hooks(self, call: dict) -> str:
        """
        before_tool hooks of a call: the reason it is blocked ("" = it goes on). An accepted updatedInput replaces
        call["arguments"] (the history keeps the model's own); the hooks' allow / ask is kept for the permission.
        """
        hook_set = self._tool_hook_set()
        if hook_set is None:
            return ""
        from engine.coding.workspace.hook_events import run_before_tool
        from engine.coding.workspace.project_hooks import BEFORE_TOOL

        if not any(hook.matches(call["name"]) for hook in hook_set.for_event(BEFORE_TOOL)):
            return ""
        try:
            verdict = await run_before_tool(self._services, self._ctx, hook_set, call["name"], call["arguments"])
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("before_tool hooks failed: %s", exc)
            # A guard that crashed must not let the call through silently: blocked, with the reason
            return f"BLOCKED: the before_tool hook could not run ({type(exc).__name__}: {exc})"
        self._hook_context(verdict.context, verdict.stop)
        if verdict.blocked:
            return verdict.blocked
        notes = [verdict.note] if verdict.note else []
        if verdict.updated_input is not None:
            refusal = self._apply_updated_input(call, verdict.updated_input)
            if refusal:
                return refusal
            notes.append(UPDATED_INPUT_NOTE.format(arguments=json.dumps(call["arguments"], ensure_ascii=False,
                                                                        default=str)[:600]))
        if notes:
            self._hook_notes = {**(getattr(self, "_hook_notes", None) or {}), call["id"]: "\n".join(notes)}
        if verdict.permission:
            self._hook_permissions = {**(getattr(self, "_hook_permissions", None) or {}), call["id"]: verdict.permission}
        return ""

    def _apply_updated_input(self, call: dict, updated: dict) -> str:
        """The hook's arguments checked against the tool's input_schema (strict): "" = applied, else the refusal."""
        from engine.tools.framework.arguments import tool_argument_check

        tool = self._tools.get(call["name"]) or self._hidden_tools.get(call["name"]) or self._services.tools.get(call["name"])
        if tool is None:
            return f"BLOCKED: a before_tool hook rewrote the arguments of {call['name']}, an unknown tool"
        checked = tool_argument_check(tool, dict(updated), strict=True)
        problems = checked.violations or checked.problems or (["not a JSON object"] if checked.malformed else [])
        if problems:
            return (f"BLOCKED: a before_tool hook rewrote the arguments of {call['name']}, but they do not match its "
                    f"parameters ({'; '.join(problems[:4])}). The call did not run.")
        call["arguments"] = checked.arguments
        return ""

    def _hook_permission(self, call: dict) -> str:
        """What the before_tool hooks said about this call's dialog: allow | ask | "" (read once)."""
        permissions = getattr(self, "_hook_permissions", None)
        return permissions.pop(call["id"], "") if permissions else ""

    async def _after_tool_hooks(self, call: dict, result: ToolResult) -> None:
        """after_tool hooks of a call that ran: their report is appended to the result the model sees."""
        notes = getattr(self, "_hook_notes", None)
        note = notes.pop(call["id"], "") if notes else ""
        hook_set = self._tool_hook_set()
        report = ""
        if hook_set is not None:
            from engine.coding.workspace.hook_events import run_after_tool
            try:
                verdict = await run_after_tool(self._services, self._ctx, hook_set, call["name"], call["arguments"],
                                               result.ok, result.output or "")
                report = verdict.note
                self._hook_context(verdict.context, verdict.stop)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning("after_tool hooks failed: %s", exc)
                report = f"[project hooks not run: {type(exc).__name__}: {exc}]"
        extra = "\n".join(part for part in (note, report) if part)
        if extra:
            result.output = f"{result.output}\n\n{extra}" if result.output else extra

    def _invocation_refusal(self, name: str) -> str:
        """
        The tools of a turn started with a /skill or a file command whose frontmatter lists allowed-tools
        (engine/agents/custom/slash_invocation.py): any other tool is refused ("" = allowed). It only narrows the
        toolbox: the permission of an allowed tool is asked as always.
        """
        rules = getattr(self._ctx, "tool_rules", None)           # a project worker's layers (projects/perimeter.py)
        for rule in rules if isinstance(rules, (list, tuple)) else ():
            if rule.refuses(name):
                return rule.refusal(name)
        allowed = getattr(self._ctx, "allowed_tools", None)
        if allowed is None or any(fnmatch.fnmatchcase(name, pattern) for pattern in allowed):
            return ""
        return (f"tool '{name}' is not allowed while this command runs (its allowed-tools: {', '.join(allowed)}). "
                "Use one of those tools, or tell the user what else would be needed.")

    # ------------------------------------------------------------------ #
    # Stop / SubagentStop and Notification
    # ------------------------------------------------------------------ #

    def _stop_event(self) -> str:
        """turn_stop for the chat's own loop, subagent_stop for a delegated agent, "" for the other loops."""
        from engine.coding.workspace.project_hooks import SUBAGENT_STOP, TURN_STOP

        if int(getattr(self._ctx, "delegation_depth", 0) or 0) > 0:
            return SUBAGENT_STOP
        return TURN_STOP if self._config.stream_to_user else ""

    async def _stop_hooks(self) -> bool:
        """
        Stop / SubagentStop hooks when the agent is about to finish: True = a hook blocked, its reason is a note and
        the run goes on (at most agent.stop_hook_continuations times). The finalize step does not run turn_stop again.
        """
        event = self._stop_event()
        hook_set = self._tool_hook_set() if event else None
        if hook_set is None or not hook_set.for_event(event):
            return False
        from engine.coding.workspace.hook_events import run_event
        from engine.core import stream_events

        continued = int(getattr(self, "_stop_continuations", 0) or 0)
        self.stop_hooks_ran = True
        try:
            outcome = await run_event(self._services, self._ctx, hook_set, event, None,
                                      {"stop_hook_active": continued > 0})
        except asyncio.CancelledError:
            raise
        except Exception as exc:                          # the hooks are a help: never break the turn
            logger.warning("%s hooks failed: %s", event, exc)
            return False
        if outcome.report and self._config.stream_to_user:
            await self._ctx.emit(stream_events.status(outcome.report[:600]))
        limit = int(getattr(self._services.settings.agent, "stop_hook_continuations", DEFAULT_STOP_CONTINUATIONS) or 0)
        if outcome.stop or not outcome.blocked or continued >= limit:     # only an explicit block goes on
            return False
        self._stop_continuations = continued + 1
        for line in outcome.context:
            self.add_note(f"Context from a project hook: {line}")
        self.add_note(STOP_HOOK_NOTE.format(reason=outcome.blocked[:2000]))
        return True

    async def _pre_compact_hooks(self) -> None:
        """pre_compact hooks before the trim in the middle of a turn (informational: the report is a status)."""
        from engine.coding.workspace.project_hooks import PRE_COMPACT

        hook_set = self._tool_hook_set()
        if hook_set is None or not hook_set.for_event(PRE_COMPACT):
            return
        from engine.coding.workspace.hook_events import run_event
        from engine.core import stream_events
        try:
            outcome = await run_event(self._services, self._ctx, hook_set, PRE_COMPACT, None, {"trigger": "auto"})
        except asyncio.CancelledError:
            raise
        except Exception as exc:                          # the hooks are a help: never break the turn
            logger.warning("pre_compact hooks failed: %s", exc)
            return
        if outcome.report and self._config.stream_to_user:
            await self._ctx.emit(stream_events.status(outcome.report[:600]))

    async def _dialog_emit(self, event) -> None:
        """The emit of a call's permission dialog: the Notification hooks start beside the waiting dialog."""
        await self._ctx.emit(event)
        if getattr(event, "type", "") == "permission_request":
            self._notify(str(event.data.get("summary") or "")[:2000], "permission_prompt")

    def _notify(self, message: str, kind: str) -> None:
        try:
            from engine.coding.workspace.hook_events import notify
            notify(self._services, self._ctx, message, kind)
        except Exception as exc:                          # the hooks are a help: never break the turn
            logger.debug("Notification hooks not started: %s", exc)

    def _notify_question(self, call: dict, result: ToolResult) -> None:
        """An ask_user question now waits for the user: the Notification hooks (approved ones only)."""
        if call["name"] == "ask_user":
            self._notify((result.output or "")[:2000], "ask_user")
