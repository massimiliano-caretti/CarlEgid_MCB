"""
The opt-in parts of the hooks (engine/coding/workspace/project_hooks.py), each behind its own switch, off by default:

  agent.hook_extra_events   the events post_compact, subagent_start and model_request. Off: hooks configured for
                            them are dropped when the set is loaded, so the set, its signature (the owner's
                            approvals) and every turn stay exactly as before
  agent.hook_mcp_handler    MCP handlers: a hook whose action calls a tool of a connected MCP server

        hooks:
          before_tool:
            - mcp_tool: mcp__policy__check_call     # the tool's name as the agent sees it (mcp__<server>__<tool>)
              arguments: {"level": "strict"}        # fixed arguments, checked against the tool's schema
              pattern: run_shell
              timeout: 30

    Off: such entries are dropped when the set is loaded (before, an entry without a command was ignored).
    On, an MCP handler never widens what may run:
      1. it belongs to the hook set, so it is authorized with the rest of it (project_hooks.authorize: the dialog
         shows the tool and its arguments; the approval is bound to them through the set's signature; a cloned
         project's handlers are asked like its commands; a denied set never runs);
      2. it calls only a tool of a connected MCP server (group "mcp": a server the owner added or approved), never
         a built-in tool; an unknown or disconnected tool fails the hook (a failing before_tool hook blocks);
      3. the call runs through the loop's own permission path (ToolExecutionMixin._run_tool_safely through
         DirectCall: argument check, the toolbox and the user's rules, plan mode, the tool's permission dialog,
         the audit), exactly like a model's call of that tool, without the before_tool / after_tool hooks again
         (no hook calls itself);
      4. never where nobody can answer a dialog (session_end, notification, /compact: hook_events.run_unattended).
    The tool's text output is the hook's output: a JSON decision in it is read as a command's (hook_protocol.py),
    except "allow", which is dropped (a handler only narrows); its reason and context reach the model fenced as
    untrusted data. A failed or refused call is a failed hook (exit code 1).
"""

from __future__ import annotations

import asyncio
import json
import logging
from typing import TYPE_CHECKING, Any

from engine.core.service_views import SettingsView, ToolTurn

if TYPE_CHECKING:
    from engine.tools.framework.base import ToolContext

logger = logging.getLogger(__name__)

MCP_PREFIX = "mcp__"
MCP_GROUP = "mcp"
EXTRA_EVENTS = ("post_compact", "subagent_start", "model_request")    # project_hooks.EXTRA_EVENTS


def _agent(services: SettingsView) -> Any:
    return getattr(getattr(services, "settings", None), "agent", None)


def extra_events_on(services: SettingsView) -> bool:
    return getattr(_agent(services), "hook_extra_events", False) is True


def mcp_handlers_on(services: SettingsView) -> bool:
    return getattr(_agent(services), "hook_mcp_handler", False) is True


def switched_on(services: SettingsView, hooks: list) -> list:
    """The hooks whose switch is on: with both switches off (the default) the list is returned as it is, unless it
    holds hooks of the extra events or MCP handlers, which are dropped."""
    if not any(hook.event in EXTRA_EVENTS or hook.mcp_tool for hook in hooks):
        return hooks
    extra, mcp = extra_events_on(services), mcp_handlers_on(services)
    return [hook for hook in hooks if (extra or hook.event not in EXTRA_EVENTS) and (mcp or not hook.mcp_tool)]


def mcp_hook(entry: dict, event: str, timeout_s: int, source: str):
    """The Hook of an {mcp_tool, arguments, pattern, timeout} entry; None when it is not valid."""
    from engine.coding.workspace.project_hooks import Hook

    name = str(entry.get("mcp_tool") or "").strip()
    arguments = entry.get("arguments") if entry.get("arguments") is not None else {}
    if not name.startswith(MCP_PREFIX) or not isinstance(arguments, dict):
        logger.info("MCP handler of %s not valid (mcp_tool must be mcp__<server>__<tool>, arguments a mapping)", event)
        return None
    try:
        text = json.dumps(arguments, ensure_ascii=False, sort_keys=True)
    except (TypeError, ValueError):
        return None
    pattern = entry.get("pattern") or entry.get("tool") or ""
    if isinstance(pattern, (list, tuple)):
        pattern = ", ".join(str(p) for p in pattern)
    # The command is what the dialog shows and what the set's signature binds: the tool and its exact arguments
    return Hook(event, f"mcp_tool {name} {text}", timeout_s, str(pattern).strip(), source, mcp_tool=name,
                mcp_arguments=text)


def _runner(services: ToolTurn, context: "ToolContext", tool):
    """A DirectCall over this one tool, with no hooks of its own (a handler never triggers hooks again)."""
    from engine.agents.loop.direct_call import DirectCall

    class HookToolCall(DirectCall):
        def _tool_hook_set(self):
            return None

    return HookToolCall(services, context, {tool.name: tool}, agent_label="hook")


def _decision(code: int, output: str, error: str, source: str):
    """
    The handler's decision, read from the tool's output inside its untrusted-content fence. It may only narrow:
    an "allow" is dropped (the tool's answer never skips a dialog), and the reason and context lines it gives reach
    the model fenced again as untrusted data. An updatedInput stays, re-checked by the loop like any hook's.
    """
    from engine.coding.workspace.hook_protocol import ALLOW, decision_of
    from engine.security.guards.injection_guard import CLOSE_MARK, fence_external, fenced_parts

    parts = fenced_parts(output)
    text = parts[0].split("\n", 1)[1].replace(CLOSE_MARK, "").strip() if parts and "\n" in parts[0] else output
    decision = decision_of(code, text, error, False)
    if decision.permission == ALLOW:
        decision.permission = ""
    if decision.block and decision.has_json:
        decision.block = fence_external(decision.block, source)
    decision.context = [fence_external(line, source) for line in decision.context]
    return decision


async def run_mcp_hook(services: ToolTurn, context: "ToolContext", hook):
    """(exit code, report, HookDecision) of an MCP handler: 0 when the tool call succeeded, 1 otherwise (refused too)."""
    code, output, error = await _call(services, context, hook)
    report = "\n".join(part for part in (output.strip(), error.strip()) if part)
    return code, report, _decision(code, output, error, hook.mcp_tool)


async def _call(services: ToolTurn, context: "ToolContext", hook) -> tuple[int, str, str]:
    from engine.agents.loop.argument_check import prepare_arguments
    from engine.coding.workspace.project_hooks import global_hooks_allowed
    from engine.core.ids import new_id

    if not mcp_handlers_on(services):
        return 1, "", "MCP handlers are off (agent.hook_mcp_handler)"
    if not global_hooks_allowed(context):
        return 1, "", "MCP handlers are not available here"
    registry = getattr(services, "tools", None)
    tool = registry.get(hook.mcp_tool) if registry is not None else None
    if tool is None or getattr(tool, "group", "") != MCP_GROUP:
        return 1, "", f"{hook.mcp_tool} is not a tool of a connected MCP server: the handler did not run"
    try:
        arguments = json.loads(hook.mcp_arguments or "{}")
    except json.JSONDecodeError:
        return 1, "", "the arguments of the MCP handler are not valid JSON"
    runner = _runner(services, context, tool)
    call = {"id": f"hook-{new_id()}", "name": tool.name, "arguments": arguments}
    prepare_arguments(runner, [call])
    try:
        result, denied = await asyncio.wait_for(runner._run_tool_safely(call), timeout=hook.timeout_s)
    except asyncio.TimeoutError:
        return -1, "", f"Timed out after {hook.timeout_s} seconds: the MCP call was abandoned."
    runner._record_audit(call, result, denied)
    output = str(result.output or "")
    if result.ok:
        return 0, output, ""
    return 1, output, "the permission system refused the call" if denied else ""
