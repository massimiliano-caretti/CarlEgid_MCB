"""
The tool, message and turn events of the hooks (engine/coding/workspace/project_hooks.py defines, loads, authorizes
and runs them; hook_protocol.py reads their JSON decisions).

  run_before_tool   PreToolUse: blocks (exit code 2, "block" / "deny", a failing CarlEgid hook), asks or allows the
                    permission, rewrites the arguments (updatedInput), adds context, stops the turn
  run_after_tool    PostToolUse: a report after the result, feedback ("block" + reason) and context for the model
  run_event         UserPromptSubmit, SessionStart, Stop, SubagentStop, PreCompact: passed or not, the report, the
                    context lines, a block reason (Stop: the turn goes on), a stop reason
  run_unattended    SessionEnd, Notification, the /compact PreCompact and PostCompact: nobody can answer a dialog,
                    so only a hook set the owner already approved (in this chat, or always for the folder) runs, and
                    never an MCP handler (its tool's own permission could need a dialog: hook_mcp.py)

What the callers do with a decision never goes past the permission system (tool_hooks.py, permission_manager.py).
"""

from __future__ import annotations

import asyncio
import json
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from engine.coding.workspace.hook_protocol import ALLOW, ASK, merged
from engine.coding.workspace.project_hooks import (BEFORE_TOOL, AFTER_TOOL, NOTIFICATION, OUTPUT_LIMIT, HookOutcome,
                                                   HookSet, approvals_for, authorize, global_hooks_allowed,
                                                   hooks_allowed, load_hooks, run_hook, summarize)
from engine.core.i18n import msg
from engine.core.service_views import ConversationStorage, SettingsView, ToolTurn

if TYPE_CHECKING:
    from engine.tools.framework.base import ToolContext

logger = logging.getLogger(__name__)

ENV_VALUE_LIMIT = 32000                   # characters of a tool input / output / prompt passed in the environment
_BACKGROUND: set[asyncio.Task] = set()    # notification hooks running beside a waiting dialog


# --------------------------------------------------------------------------- #
# Environment of the event hooks
# --------------------------------------------------------------------------- #

def _clip(text: str) -> str:
    return text if len(text) <= ENV_VALUE_LIMIT else text[:ENV_VALUE_LIMIT] + "\n[...cut]"


def tool_env(tool_name: str, arguments: dict, ok: bool | None = None, output: str | None = None) -> dict[str, str]:
    """What a tool hook gets: the tool name, its arguments (JSON) and, after the call, its outcome."""
    env = {"CARLEGID_TOOL_NAME": tool_name,
           "CARLEGID_TOOL_INPUT": _clip(json.dumps(arguments or {}, ensure_ascii=False, default=str))}
    if ok is not None:
        env["CARLEGID_TOOL_OK"] = "1" if ok else "0"
        env["CARLEGID_TOOL_OUTPUT"] = _clip(output or "")
    return env


def prompt_env(text: str) -> dict[str, str]:
    return {"CARLEGID_PROMPT": _clip(text or "")}


def _not_run(refusal: str) -> str:
    return f"[project hooks not run: {refusal}]"


def _errors(outcomes: list[HookOutcome]) -> str:
    """The report lines of the non-blocking errors only ("" = none)."""
    failed = [outcome for outcome in outcomes if outcome.ok and outcome.decision.error]
    return summarize(failed) if failed else ""


# --------------------------------------------------------------------------- #
# Tool events
# --------------------------------------------------------------------------- #

@dataclass
class ToolHookVerdict:
    blocked: str = ""                     # reason the call is blocked ("" = it may run)
    note: str = ""                        # line appended to the result the model reads ("" = nothing)
    permission: str = ""                  # allow | ask: what the hooks said about the dialog ("" = nothing)
    updated_input: dict | None = None     # the arguments the hooks want the call to run with (re-validated by the loop)
    context: list[str] = field(default_factory=list)   # additionalContext: step notes for the model
    stop: str = ""                        # "continue": false -> the turn ends with this reason


def _blocked_text(outcome: HookOutcome, tool_name: str) -> str:
    from engine.coding.analysis.output_digest import smart_truncate

    how = f"exit code {outcome.code}" if outcome.code else "decision: block"
    return (f"BLOCKED by a hook ({outcome.hook.source or 'project'}) before {tool_name}: $ {outcome.command} -> {how}\n"
            f"{smart_truncate(outcome.reason, OUTPUT_LIMIT)}\n"
            "Do not retry the same call: follow the reason or propose an alternative.")


async def run_before_tool(services: ToolTurn, context: "ToolContext", hook_set: HookSet, tool_name: str,
                          arguments: dict) -> ToolHookVerdict:
    """
    before_tool hooks matching the tool, in order: the first that blocks (a CarlEgid hook that fails or times out,
    exit code 2, a "block" / "deny" decision, "continue": false) blocks the call with its reason. Otherwise their
    decisions together (hook_protocol.merged). Hooks the user did not allow do not run (the call goes on, with a note).
    """
    hooks = [hook for hook in hook_set.for_event(BEFORE_TOOL) if hook.matches(tool_name)]
    if not hooks:
        return ToolHookVerdict()
    refusal = await authorize(services, context, hook_set)
    if refusal:
        return ToolHookVerdict(note=_not_run(refusal))
    env, data = tool_env(tool_name, arguments), {"tool_name": tool_name, "tool_input": arguments}
    outcomes = []
    for hook in hooks:
        outcome = await run_hook(services, context, hook, hook_set.root, env=env, data=data)
        outcomes.append(outcome)
        if not outcome.ok or outcome.decision.stop:
            return ToolHookVerdict(blocked=_blocked_text(outcome, tool_name) if not outcome.ok
                                   else f"Stopped by a hook: {outcome.decision.stop}",
                                   context=list(outcome.decision.context), stop=outcome.decision.stop)
    decision = merged([outcome.decision for outcome in outcomes])
    permission = decision.permission if decision.permission in (ALLOW, ASK) else ""
    return ToolHookVerdict(note=_errors(outcomes), permission=permission, updated_input=decision.updated_input,
                           context=decision.context)


async def run_after_tool(services: ToolTurn, context: "ToolContext", hook_set: HookSet, tool_name: str,
                         arguments: dict, ok: bool, output: str) -> ToolHookVerdict:
    """after_tool hooks matching the tool: the report (note) with the hooks' feedback, their context and stop."""
    hooks = [hook for hook in hook_set.for_event(AFTER_TOOL) if hook.matches(tool_name)]
    if not hooks:
        return ToolHookVerdict()
    refusal = await authorize(services, context, hook_set)
    if refusal:
        return ToolHookVerdict(note=_not_run(refusal))
    env = tool_env(tool_name, arguments, ok, output)
    data = {"tool_name": tool_name, "tool_input": arguments, "tool_response": {"success": bool(ok), "output": output}}
    outcomes = [await run_hook(services, context, hook, hook_set.root, env=env, data=data) for hook in hooks]
    decision = merged([outcome.decision for outcome in outcomes])
    report = summarize(outcomes)
    if decision.block:                                # PostToolUse "block": the reason goes to the model
        report += f"\n[hook feedback] {decision.block}"
    return ToolHookVerdict(note=report, context=decision.context, stop=decision.stop)


# --------------------------------------------------------------------------- #
# Message and turn events
# --------------------------------------------------------------------------- #

@dataclass
class EventResult:
    passed: bool = True                   # False: a hook failed (CarlEgid) or blocked
    report: str = ""
    context: list[str] = field(default_factory=list)
    blocked: str = ""                     # the reason of an explicit block (exit code 2, "decision": "block")
    failure: str = ""                     # the output of a CarlEgid hook that failed (not 0, timeout)
    stop: str = ""                        # "continue": false


async def run_event(services: ToolTurn, context: "ToolContext", hook_set: HookSet, event: str,
                    env: dict[str, str] | None = None, data: dict[str, Any] | None = None) -> EventResult:
    """
    Hooks of a message / turn event (prompt_submit, chat_start, turn_stop, subagent_stop, pre_compact). No hooks for
    the event = EventResult(). Hooks the user did not allow never block: passed, with a note as the report.
    """
    hooks = hook_set.for_event(event)
    if not hooks:
        return EventResult()
    refusal = await authorize(services, context, hook_set)
    if refusal:
        return EventResult(report=_not_run(refusal))
    return await _run_all(services, context, hook_set, hooks, env, data)


async def _run_all(services: SettingsView, context, hook_set: HookSet, hooks: list, env, data) -> EventResult:
    outcomes = []
    for hook in hooks:
        await context.status(msg("Project hook: {command}", command=hook.command[:120]))
        outcomes.append(await run_hook(services, context, hook, hook_set.root, env=env, data=data))
    decision = merged([outcome.decision for outcome in outcomes])
    failed = next((outcome for outcome in outcomes if not outcome.ok), None)
    return EventResult(passed=failed is None and not decision.stop, report=summarize(outcomes), context=decision.context,
                       blocked=decision.block, failure=failed.reason if failed is not None else "", stop=decision.stop)


def _approved(services: ConversationStorage, context: "ToolContext", hook_set: HookSet) -> bool:
    """The owner already approved this exact hook set (this chat, or always for the folder) and did not deny it."""
    if not (hooks_allowed(context) if hook_set.project else global_hooks_allowed(context)):
        return False
    approvals = approvals_for(services)
    signature = hook_set.signature
    return (not approvals.is_denied(context.conversation_id, signature)
            and approvals.is_approved(hook_set.root, signature, context.conversation_id))


async def run_unattended(services: ConversationStorage, context: "ToolContext", event: str,
                         data: dict[str, Any] | None = None, env: dict[str, str] | None = None) -> EventResult:
    """The hooks of an event nobody can answer a dialog for: only an already approved set runs (no dialog ever)."""
    try:
        hook_set = load_hooks(services, context)
        hooks = [hook for hook in hook_set.for_event(event) if not hook.mcp_tool] if hook_set is not None else []
        if not hooks:
            return EventResult()
        if not _approved(services, context, hook_set):
            logger.info("%s hooks not run: not approved yet (no dialog can be shown now)", event)
            return EventResult()
        return await _run_all(services, context, hook_set, hooks, env, data)
    except asyncio.CancelledError:
        raise
    except Exception as exc:                          # the hooks are a help: never break what called them
        logger.warning("%s hooks failed: %s", event, exc)
        return EventResult()


def unattended_context(services: ConversationStorage, conversation: dict, owner: bool) -> "ToolContext":
    """A tool context for the hooks of a chat outside a turn (delete, /compact): its code folder, no stream."""
    from engine.tools.framework.base import ToolContext

    async def nowhere(event) -> None:
        return None

    folder = conversation.get("code_folder") if owner else None
    root = Path(folder) if folder and Path(folder).is_dir() else None
    return ToolContext(conversation_id=conversation["id"], model_name="", services=services, emit=nowhere,
                       computer_access=owner, restricted=not owner, user_id=conversation.get("user_id"),
                       project_root=root)


def notify(services: ConversationStorage, context: "ToolContext", message: str, kind: str) -> None:
    """Notification hooks beside a dialog that waits for the user (permission_prompt | ask_user): never awaited."""
    if not global_hooks_allowed(context):
        return
    task = asyncio.get_running_loop().create_task(
        run_unattended(services, context, NOTIFICATION, {"message": message, "notification_type": kind}))
    _BACKGROUND.add(task)
    task.add_done_callback(_BACKGROUND.discard)


async def outside_turn(services: ConversationStorage, conversation: dict, owner: bool, event: str,
                       data: dict[str, Any] | None = None) -> None:
    """session_end (the chat is deleted) or pre_compact of /compact: the chat's approved hooks, no turn running."""
    if owner:
        await run_unattended(services, unattended_context(services, conversation, owner), event, data)
