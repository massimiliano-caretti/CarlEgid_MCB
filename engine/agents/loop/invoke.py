"""
One invocation path for the tool calls that do not come from a model's turn (AR-5): the scheduler, the API routes the
owner's buttons call, internal callers whose arguments come from model / user / remote input. The model's own calls,
code mode, turn tools, sub-agents and the MCP server (DirectCall) already share the loop's _run_tool_safely; this is
the narrower path for a caller that has no loop and nobody to ask.

  invoke_tool(services, context, name, arguments, origin, tool=None)
      the same argument check as a model's call, always strict (engine/agents/loop/argument_check.py: the ONE
      normalised dict, AR-3) and the tool's expand_arguments; the network user's restrictions
      (access_guard.check_restricted_call); the user's path permission rules (a deny refuses; an ask refuses when
      nobody can answer, origin "scheduler"; for "api" the owner's own click on that action is the answer); the
      structured result checked (agent.tool_output_validation); one audit row whose agent label is the origin.
      No permission dialog: the action the origin stands for (the goal the owner set, the button the owner pressed)
      is the consent, as before.

      A call for a temporary chat (a painted edit, a canvas export of one) runs inside its scope, as its turns do
      (engine/storage/temporary_chat: its writes stay in its folder, ComfyUI keeps nothing); a caller already inside
      it (the Media studio) is left as it is.

      Every call runs inside one ProcessScope (engine/core/platform/processes.py), as a model's call does
      (engine/agents/loop/tools.py): a call that is stopped (the Media studio's Stop, a cancelled scheduled job)
      ends the programs its tool started from its threads, whole trees, at once (an audio separation, a render
      would run on for nobody otherwise). A tool that opens its own scope (separate_audio: its program ends before
      its GPU use is given back) nests inside this one: each scope ends its own programs.

  ORIGINS  scheduler / api / mcp / internal. "mcp" names the MCP server's calls, which go through run_call
           (engine/integrations/mcp_server.py: the full dialog path), never through here.

agent.checked_outside_calls (default on): off = the tool runs directly, as before AR-5 (no checks, no audit row).
The direct `Tool().run(` call sites left in the engine are listed and classified by
tests/unit/agents/loop/test_tool_invocation_paths.py.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from engine.core.platform.processes import ProcessScope
from engine.core.temporary_scope import running_tool
from engine.tools.framework.temporary_refusal import with_notes
from engine.agents.loop.argument_check import structured_check
from engine.core.ids import new_id
from engine.tools.framework.arguments import tool_argument_check
from engine.tools.framework.base import ERROR_INVALID_INPUT, ERROR_PROTOCOL, Tool, ToolContext, ToolResult
from engine.tools.framework.validation import OUTPUT_WARN
from engine.core.service_views import PermissionsSandbox, SettingsView, ToolTurn

logger = logging.getLogger(__name__)

ORIGIN_SCHEDULER, ORIGIN_API, ORIGIN_MCP, ORIGIN_INTERNAL = "scheduler", "api", "mcp", "internal"
ORIGINS = (ORIGIN_SCHEDULER, ORIGIN_API, ORIGIN_MCP, ORIGIN_INTERNAL)
UNATTENDED = frozenset({ORIGIN_SCHEDULER})           # nobody to answer a path rule's "ask"


def _agent(services: SettingsView):
    return getattr(getattr(services, "settings", None), "agent", None)


def checks_enabled(services: SettingsView) -> bool:
    return bool(getattr(_agent(services), "checked_outside_calls", True))


async def invoke_tool(services: ToolTurn, context: ToolContext, name: str, arguments: Any, origin: str,
                      tool: Tool | None = None) -> ToolResult:
    """One call from outside a model's turn (module docstring). tool: the instance to run (default: the registry's)."""
    from engine.core.temporary_scope import active
    from engine.storage import temporary_chat

    layout = None if active() else temporary_chat.layout_of(getattr(context, "conversation_id", None))
    with temporary_chat.turn(layout), ProcessScope():   # None (an ordinary chat): nothing changes
        return await _invoke(services, context, name, arguments, origin, tool)


async def _invoke(services: ToolTurn, context: ToolContext, name: str, arguments: Any, origin: str,
                  tool: Tool | None) -> ToolResult:
    if origin not in ORIGINS or origin == ORIGIN_MCP:
        raise ValueError(f"invoke_tool: origin must be one of scheduler, api, internal (got {origin!r})")
    tool = tool if tool is not None else services.tools.get(name)
    if tool is None:
        return ToolResult.failure(f"tool '{name}' not available", ERROR_PROTOCOL)
    if not isinstance(arguments, dict):
        return ToolResult.failure("tool arguments must be a JSON object", ERROR_PROTOCOL)
    if not checks_enabled(services):
        with running_tool(tool.name) as notes:
            return with_notes(await tool.run(arguments, context), notes)
    call = {"id": f"{origin}-{new_id()}", "name": name, "arguments": dict(arguments)}     # the caller's dict untouched
    result, denied = await _checked_run(services, context, tool, call, origin)
    _audit(services, context, tool, call, result, denied, origin)
    return result


async def _checked_run(services: PermissionsSandbox, context: ToolContext, tool: Tool, call: dict, origin: str) -> tuple[ToolResult, bool]:
    checked = tool_argument_check(tool, call["arguments"], True)
    if checked.malformed:
        return ToolResult.failure("tool arguments must be a JSON object", ERROR_PROTOCOL), False
    if checked.violations:
        logger.info("Arguments of %s refused (%s call): %s", tool.name, origin, checked.violations)
        return ToolResult.failure(checked.refusal(tool.name), ERROR_INVALID_INPUT), False
    call["arguments"] = checked.arguments
    expand = getattr(tool, "expand_arguments", None)
    if callable(expand):
        try:
            expanded = expand(call["arguments"], context)
            if isinstance(expanded, dict):
                call["arguments"] = expanded
        except Exception as exc:                            # the tool's run() reports the problem itself
            logger.debug("Arguments of %s not expanded: %s", tool.name, exc)
    try:
        from engine.tools.framework.access_guard import check_restricted_call

        refusal = await check_restricted_call(tool, call["arguments"], context)
        if not refusal:
            refusal = await _path_rule_refusal(services, context, tool, call["arguments"], origin)
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        return ToolResult.failure(f"invalid arguments for {tool.name} ({type(exc).__name__}: {str(exc)[:200]})",
                                  ERROR_INVALID_INPUT), False
    if refusal:
        return ToolResult.failure(refusal), True
    with running_tool(tool.name) as notes:              # a temporary chat: its refused writes fail the tool
        result = with_notes(await tool.run(call["arguments"], context), notes)
    mode = str(getattr(_agent(services), "tool_output_validation", "") or OUTPUT_WARN).strip().lower()
    return structured_check(tool, call, result, mode), False


async def _path_rule_refusal(services: PermissionsSandbox, context: ToolContext, tool: Tool, arguments: dict, origin: str) -> str:
    """The user's path rules for this call: a deny always refuses, an ask refuses when nobody can answer it."""
    from engine.security.permissions.path_rules import ACTION_ASK, ACTION_DENY

    path_rules = getattr(services, "path_rules", None)
    if path_rules is None:
        return ""
    decision = await asyncio.to_thread(path_rules.evaluate, tool, arguments, context)
    action = getattr(decision, "action", None)
    if action == ACTION_DENY:
        return (f"a permission rule of the user DENIES {tool.name} on {decision.target} "
                f"(rule: {decision.rule.scope} '{decision.rule.path}')")
    if action == ACTION_ASK and origin in UNATTENDED:
        return (f"a permission rule of the user asks before {tool.name} on {decision.target}, and nobody can answer "
                f"a {origin} run: not run")
    return ""


def _audit(services: PermissionsSandbox, context: ToolContext, tool: Tool, call: dict, result: ToolResult, denied: bool,
           origin: str) -> None:
    """One audit row (agent label = the origin); an error of the log never stops the caller."""
    from engine.maintenance.audit_log import OUTCOME_DENIED, OUTCOME_ERROR, OUTCOME_OK

    outcome = OUTCOME_DENIED if denied else (OUTCOME_OK if result.ok else OUTCOME_ERROR)
    try:
        try:
            redacted = tool.redact_arguments(call["arguments"], context)
        except Exception:                                   # a broken hook: hide the values
            redacted = {key: "••••••" for key in call["arguments"]}
        services.audit.record(tool.name, call["arguments"] if redacted is None else redacted, outcome,
                              tool.audit_summary(result), context.conversation_id, context.user_id, origin)
    except Exception as exc:
        logger.warning("Audit log not updated: %s", exc)
