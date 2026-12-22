"""
The argument and result checks of the agent loop's tool calls (engine/tools/framework/arguments.py and validation.py
are the one check; this module is where the loop, and the MCP server through the same loop path, apply them).

  prepare_arguments(loop, calls)    before anything reads the arguments (permissions, hooks, the tool): each call's
                                    arguments normalised to the tool's input schema (a NEW dictionary: the history
                                    keeps the model's call as written, prompt cache; in strict mode the optional
                                    nulls left out: the dict validated is the dict run), a tool's expand_arguments
                                    applied, a trace event per conversion; in strict mode the verdict is kept for
                                    argument_refusal()
  argument_refusal(loop, tool, call)
                                    the ToolResult refusing a call whose arguments violate the schema (error_kind
                                    "invalid_input", the violations named with the expected shape, so the model can
                                    retry); None = the call goes on. A call that did not pass through
                                    prepare_arguments (the MCP server's direct calls) is checked here, once
  strict_refusal(tool, call)        the same refusal without a loop (the check itself)
  checked_result(loop, tool, call, result)
                                    the result's structured payload (ToolResult.structured) checked against the
                                    tool's output schemas (its operation's and its advertised one): validation.
                                    check_structured; structured_check(tool, call, result, mode) without a loop

The modes: agent.tool_argument_validation ("strict", the default, refuses such calls; "report" = the behaviour
before strict validation: the problems are reported, the tool runs and decides) and agent.tool_output_validation
(warn | strict | off) for the model's own turns. A runner that is a protocol boundary declares its own fixed modes
with the attributes `argument_validation` / `output_validation` (the MCP server's DirectCall: always strict, because
"Servers MUST validate all tool inputs" and "MUST provide structured results that conform to this schema").
"""

from __future__ import annotations

import logging
from typing import Any

from engine.core.service_views import SettingsView
from engine.tools.framework.arguments import ArgumentCheck, tool_argument_check
from engine.tools.framework.base import ERROR_INVALID_INPUT, ToolResult
from engine.tools.framework.validation import OUTPUT_WARN, check_structured

logger = logging.getLogger(__name__)

STRICT = "strict"
REPORT = "report"


def _agent_setting(services: SettingsView, name: str, default: str) -> str:
    agent = getattr(getattr(services, "settings", None), "agent", None)
    return str(getattr(agent, name, default) or default).strip().lower()


def strict_validation(loop) -> bool:
    """The runner's argument mode is strict: its own declaration, else agent.tool_argument_validation (default)."""
    declared = getattr(loop, "argument_validation", None)
    mode = str(declared).strip().lower() if declared else _agent_setting(loop._services, "tool_argument_validation", STRICT)
    return mode != REPORT


def output_validation(loop) -> str:
    """The runner's output mode: its own declaration, else agent.tool_output_validation (default warn)."""
    declared = getattr(loop, "output_validation", None)
    return str(declared).strip().lower() if declared else _agent_setting(loop._services, "tool_output_validation",
                                                                          OUTPUT_WARN)


def prepare_arguments(loop, calls: list[dict]) -> None:
    """The arguments of each call checked and normalised before anything reads them (module docstring)."""
    strict = strict_validation(loop)
    verdicts = loop.__dict__.setdefault("_argument_verdicts", {})
    for call in calls:
        tool = loop._tools.get(call["name"]) or loop._hidden_tools.get(call["name"])
        if tool is None:
            continue
        original = call.get("arguments")
        checked = tool_argument_check(tool, original, strict)
        if strict and not checked.malformed:
            verdicts[call["id"]] = checked
        arguments, changed = checked.arguments, checked.converted
        expand = getattr(tool, "expand_arguments", None)     # e.g. run_python edits -> the full fixed script
        if callable(expand) and isinstance(arguments, dict) and not checked.violations:
            try:
                expanded = expand(arguments, loop._ctx)
            except Exception as exc:                        # the tool's run() reports the problem itself
                logger.debug("Arguments of %s not expanded: %s", call["name"], exc)
                expanded = arguments
            if isinstance(expanded, dict):
                arguments = expanded
        if arguments is not original:                       # the normalised dict (converted, nulls left out, expanded)
            call["arguments"] = arguments
        if checked.dropped:
            logger.debug("Optional nulls of %s left out: %s", call["name"], checked.dropped)
        if not changed:
            continue
        logger.info("Arguments of %s converted to the schema types: %s", call["name"], changed)
        trace = getattr(loop, "_trace", None)
        if trace is not None:
            trace.event("argument_coercion", f"{call['name']}: {', '.join(changed)}", problem=False,
                        tool=call["name"], parameters=changed)


def _strict_verdict(tool, call: dict, checked: ArgumentCheck | None) -> ArgumentCheck:
    """The strict check of a call: `checked` (the verdict prepare_arguments kept), else run now (arguments normalised)."""
    if checked is None:
        checked = tool_argument_check(tool, call.get("arguments"), True)
        if not checked.malformed and checked.arguments is not call.get("arguments") and not checked.violations:
            call["arguments"] = checked.arguments            # the dict validated is the dict run (AR-3)
    return checked


def strict_refusal(tool, call: dict, checked: ArgumentCheck | None = None) -> ToolResult | None:
    """The invalid_input refusal of a call whose arguments violate the tool's schema; None = it runs (normalised)."""
    checked = _strict_verdict(tool, call, checked)
    if checked.malformed or not checked.violations:
        return None
    return ToolResult.failure(checked.refusal(tool.name), ERROR_INVALID_INPUT)


def argument_refusal(loop, tool, call: dict) -> ToolResult | None:
    """The invalid_input refusal of a call whose arguments violate the tool's schema (strict mode); None = it runs."""
    if getattr(loop, "desk_owner_turn", False) is True and "```desk" in str(call.get("arguments")):
        from engine.tools.desktop.desk_turn import BLOCK_IN_TOOL     # DESK-11's plan runs only as the reply's text
        return ToolResult.failure(BLOCK_IN_TOOL, ERROR_INVALID_INPUT)
    if not strict_validation(loop):
        return None
    verdicts = loop.__dict__.get("_argument_verdicts") or {}
    checked = _strict_verdict(tool, call, verdicts.pop(call.get("id"), None))
    if checked.malformed or not checked.violations:
        return None
    logger.info("Arguments of %s refused (strict validation): %s", tool.name, checked.violations)
    trace = getattr(loop, "_trace", None)
    if trace is not None:
        trace.event("argument_refused", f"{tool.name}: {'; '.join(checked.violations)[:200]}", problem=True,
                    tool=tool.name, violations=checked.violations)
    return ToolResult.failure(checked.refusal(tool.name), ERROR_INVALID_INPUT)


def structured_check(tool, call: dict, result: ToolResult, mode: str) -> ToolResult:
    """check_structured for one call: the operation the call names picks the operation's output schema."""
    if getattr(result, "structured", None) is None:
        return result
    from engine.tools.framework.operations import chosen_operation, operation_keys, operation_specs

    specs = operation_specs(tool)
    operation = chosen_operation(call.get("arguments"), specs, operation_keys(tool)[0]) if specs else ""
    return check_structured(tool, result, mode, operation)


def checked_result(loop, tool, call: dict, result: ToolResult) -> ToolResult:
    """The result of a call with its structured payload checked (nothing to do for a text-only result)."""
    return structured_check(tool, call, result, output_validation(loop))


def named_tools_enabled(settings: Any) -> bool:
    return bool(getattr(getattr(settings, "agent", None), "enable_named_tools", False))


def enabled_by_name(loop: Any, name: str, known: Any) -> Any:
    """
    A tool the model calls by name that exists but was not offered in this turn (agent.enable_named_tools).

    Found in live chats (scan of 2026-10-25): analyze_image, locate_me, listen, hardware_sensors, run_shell and
    edit_file called by name six times and answered "tool '...' not available. Tools: ..."; the model then guessed
    another route or gave up (a step lost each time, once the whole answer). find_tools would have enabled each of them.

    enabled_by_name(loop, name, known) -> the Tool, now offered, or None
      `known` is the registry's tool of that name (None: an invented name, the error as before). It is enabled with
      the loop's own _enable_tools, the path of find_tools: the same availability policy (computer access, a network
      user's limits, plan mode / read-only turn, the project's toolbox) and the same context budget, so a tool a turn
      may not have is never reached this way; the call then goes through validation and permissions as any other.
    """
    if known is None or not named_tools_enabled(getattr(loop, "_services", None) and loop._services.settings):
        return None
    loop._enable_tools([name])
    tool = loop._tools.get(name)
    if tool is not None:
        logger.info("Tool %s called by name and not offered: enabled as find_tools would (agent.enable_named_tools)",
                    name)
    return tool
