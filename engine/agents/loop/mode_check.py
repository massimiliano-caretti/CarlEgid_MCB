"""
The chat's permission mode (engine/security/permissions/permission_modes.py) and the permission guardian
(engine/security/permissions/guardian.py) in the agent loop.

  accepts_edit()  accept_edits: an in-project file edit or creation becomes an "allow" outcome of the permission
                  request, exactly like a permission rule's allow (permission_manager.request still asks for anything
                  that always asks, is forced, has an impact that asks or installs; the destructive guard still asks
                  inside the tool)
  guardian_for()  the guardian's review, awaited by the permission manager only when a dialog is about to be shown;
                  None when agent.permission_guardian is off (the request is then exactly as before). At level auto
                  with agent.action_risk on, the action-risk classifier's verdict decides (risk_check.py)
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
from typing import Any

from engine.security.permissions import guardian as guardian_policy
from engine.security.permissions.permission_modes import FILE_OP_PROGRAMS, inside
from engine.security.permissions.permission_rules import ALIASES, SHELL_TOOLS, _command_of, _unknown_program, parse_command

logger = logging.getLogger(__name__)

EDIT_TOOLS = frozenset(ALIASES["Edit"])
READ_TOOLS = frozenset(ALIASES["Read"])
GUARDIAN_MODEL_TIMEOUT_S = 12.0


# --------------------------------------------------------------------------- #
# What a call touches, as the checks before the dialog found it
# --------------------------------------------------------------------------- #

def _targets_inside(tool: Any, arguments: dict, context: Any) -> bool:
    from engine.tools.framework.call_paths import call_target_paths

    try:
        targets = call_target_paths(tool, arguments, context)
    except Exception as exc:                              # malformed arguments: nothing to judge
        logger.debug("Paths of %s not read for the permission mode: %s", tool.name, exc)
        return False
    return bool(targets) and all(inside(target, context.project_root) for target in targets)


def _shell_facts(tool: Any, arguments: dict, context: Any, impact: Any) -> dict[str, Any]:
    """What a shell line does: its programs (parsed), and whether its whole impact stays in the project."""
    from engine.security.permissions.impact.model import NO_TOUCH, READERS

    command = _command_of(tool.name, arguments)
    parsed = parse_command(command) if command else None
    invocations = [inv for inv in (parsed.invocations if parsed and parsed.ok else []) if inv.argv]
    names = [os.path.basename(inv.argv[0]) for inv in invocations]
    dynamic = parsed is None or not parsed.ok or any(_unknown_program(inv) for inv in invocations) or bool(
        getattr(impact, "opaque", None))
    sudo = any(inv.sudo for inv in invocations) or bool(getattr(impact, "sudo", False)) or "sudo" in names
    remote = any(inv.remote for inv in invocations)
    paths = [*getattr(impact, "writes", []), *getattr(impact, "reads", [])] if impact is not None else []
    contained = impact is not None and all(inside(path, context.project_root) for path in paths)
    return {"names": names, "dynamic": dynamic or remote, "sudo": sudo, "contained": contained and bool(invocations),
            "deletes": bool(getattr(impact, "deletes", None)), "file_ops": bool(names) and set(names) <= FILE_OP_PROGRAMS,
            "readers": bool(names) and set(names) <= (READERS | NO_TOUCH | FILE_OP_PROGRAMS)}


def _destructive(tool: Any, arguments: dict) -> bool:
    from engine.security.guards.destructive_guard import is_candidate

    try:
        return is_candidate(tool.name, arguments)
    except Exception:                                     # unsure: treated as destructive
        return True


def _project_turn(loop: Any) -> bool:
    ctx = loop._ctx
    return bool(ctx.interactive and not ctx.restricted and not ctx.plan_mode and ctx.project_root is not None
                and not getattr(ctx, "delegation_depth", 0))


# --------------------------------------------------------------------------- #
# accept_edits
# --------------------------------------------------------------------------- #

def accepts_edit(loop: Any, tool: Any, arguments: dict, paths: Any, ruled: Any) -> bool:
    """True when the chat's accept_edits mode approves this call (an in-project edit or creation, nothing else)."""
    permissions = loop._services.permissions
    accepts = getattr(permissions, "accepts_edits", None)
    if not (callable(accepts) and accepts(loop._ctx.conversation_id)) or not _project_turn(loop):
        return False
    if ruled is not None or (paths is not None and paths.rule_action is not None):
        return False                                      # a permission or path rule decides
    try:
        if tool.name in EDIT_TOOLS:
            return _targets_inside(tool, arguments, loop._ctx)
        if tool.name in SHELL_TOOLS:
            facts = _shell_facts(tool, arguments, loop._ctx, getattr(paths, "impact", None))
            return (facts["file_ops"] and facts["contained"] and not facts["dynamic"] and not facts["sudo"]
                    and not facts["deletes"] and not _destructive(tool, arguments))
    except Exception as exc:                              # unsure: the normal dialog
        logger.debug("accept_edits not judged for %s: %s", tool.name, exc)
    return False


# --------------------------------------------------------------------------- #
# The guardian
# --------------------------------------------------------------------------- #

def facts_of(loop: Any, tool: Any, call: dict, paths: Any, ruled: Any, manager: dict) -> guardian_policy.GuardianFacts:
    ctx, arguments = loop._ctx, call["arguments"]
    impact = getattr(paths, "impact", None)
    facts = guardian_policy.GuardianFacts(
        tool=tool.name, interactive=bool(ctx.interactive) and not getattr(ctx, "delegation_depth", 0),
        restricted=bool(ctx.restricted),
        outward=bool(manager.get("outward")) or bool(getattr(tool, "outward", False)) or loop._always_confirm(tool, call),
        destructive=_destructive(tool, arguments) or bool(getattr(impact, "deletes", None)),
        installs=bool(manager.get("installs")) or bool(getattr(impact, "packages", None)) or tool.name == "install_package",
        network=bool(getattr(impact, "network", False)), hosts=list(getattr(impact, "hosts", None) or []),
        git_remote=bool(getattr(impact, "git_remote", None)), processes=bool(getattr(impact, "processes", None)),
        rule=ruled is not None or bool(manager.get("rule")) or (paths is not None and paths.rule_action is not None),
        always_ask=bool(manager.get("always_ask")), force_ask=bool(manager.get("force_ask")),
        impact_ask=bool(manager.get("impact_ask")))
    if ctx.project_root is None:
        return facts
    if tool.name in SHELL_TOOLS:
        shell = _shell_facts(tool, arguments, ctx, impact)
        facts.dynamic, facts.sudo = shell["dynamic"], shell["sudo"]
        facts.in_project, facts.reversible = shell["contained"], shell["readers"] and not shell["deletes"]
    elif tool.name in EDIT_TOOLS or tool.name in READ_TOOLS:
        facts.in_project = _targets_inside(tool, arguments, ctx)
        facts.reversible = True
    return facts


def guardian_for(loop: Any, tool: Any, call: dict, paths: Any, ruled: Any, summary: Any):
    """The review the permission manager awaits before a dialog; None when the guardian is off."""
    mode = guardian_policy.level(getattr(loop._services, "settings", None))
    auto_chat = getattr(getattr(loop._services, "permissions", None), "auto_mode", None)
    if callable(auto_chat) and auto_chat(loop._ctx.conversation_id) is True:
        mode = guardian_policy.AUTO                    # the chat's permission mode "auto" (agent.auto_mode on)
    if mode == guardian_policy.OFF:
        return None

    async def review(manager: dict) -> guardian_policy.Review:
        facts = facts_of(loop, tool, call, paths, ruled, manager)
        result = guardian_policy.assess(facts, mode)
        settings = getattr(loop._services, "settings", None)
        if mode == guardian_policy.AUTO and getattr(getattr(settings, "agent", None), "action_risk", False) is True:
            from engine.agents.loop import risk_check     # agent.action_risk: imported only when on
            result = await risk_check.reviewed(loop, tool, call, paths, facts, result)
            if result.refuse:
                return result
        if result.approve:
            _record(loop, tool, summary, result)
            return result
        return await _with_model(loop, tool, call, summary, result)
    return review


def _record(loop: Any, tool: Any, summary: Any, review: guardian_policy.Review) -> None:
    """An auto-approval: in the log (permission_manager) and in the turn's activity (the trace; the status line)."""
    approved = getattr(loop, "guardian_approvals", None)
    if approved is None:
        approved = loop.guardian_approvals = []
    approved.append({"tool": tool.name, "summary": str(summary), "risk": review.risk})
    trace = getattr(loop, "_trace", None)
    if trace is not None:
        trace.event("guardian", f"approved {tool.name}: {str(summary)[:120]}", problem=False)


async def _with_model(loop: Any, tool: Any, call: dict, summary: Any, review: guardian_policy.Review):
    """The model's line when a side call cannot touch the chat's prompt cache (D86); else the impact line, said so."""
    services, model = loop._services, loop._ctx.model_name
    residency = getattr(services, "residency", None)
    if residency is None or not model or residency.holds_chat_cache(model):
        review.note = guardian_policy.busy_note()
        return review
    prompt = guardian_policy.MODEL_PROMPT.format(
        tool=tool.name, summary=str(summary)[:400], arguments=json.dumps(loop._public_arguments(call), default=str)[:1200],
        impact=f"{review.risk}: {review.text}")

    async def job():
        return await services.ollama.chat(model, [{"role": "user", "content": prompt}], think=False,
                                          options={"num_predict": 60, "temperature": 0})
    try:
        answer = await asyncio.wait_for(residency.side_calls.run(model, job), GUARDIAN_MODEL_TIMEOUT_S)
    except asyncio.CancelledError:
        raise
    except Exception as exc:                              # a slow or failed side call: the impact line stands
        logger.info("Permission guardian: no model line (%s)", type(exc).__name__)
        return review
    return guardian_policy.with_model_line(review, str((answer or {}).get("content") or ""), model)
