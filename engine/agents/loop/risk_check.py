"""
The action-risk classifier (engine/security/action_risk/) in the agent loop: with agent.action_risk on, the permission
guardian at level auto (agent.permission_guardian auto, or a chat in the Auto mode) judges every request that is about
to reach the dialog with it.

  reviewed()   the guardian's review with the classifier's verdict: allow = approved for this call only (the
               manager still shows the dialog when anything it knows always asks), ask = the dialog as before,
               refuse = no dialog, the call refused (refusal(): the model is told the rule)
  judge()      the verdict: the deterministic rules, then the separate read-only reviewer for an undecided request
               (agent.action_risk_reviewer: a small local model, called with no tools, only when it is local, loaded or
               able to load without evicting anything, not holding a chat's prompt cache and not the acting model;
               REVIEW_TIMEOUT_S at most). Anything else, or no reviewer = ask: the turn never waits on a missing model
  every verdict is kept for the call's audit row (rule_check.with_verdict: decided_by "...; action risk ask (...)")

With agent.action_risk off nothing here runs: the guardian and the dialog are exactly as before.
"""

from __future__ import annotations

import asyncio
import dataclasses
import logging
import time
from typing import Any

from engine.core.i18n import msg
from engine.tools.framework.base import ToolResult

logger = logging.getLogger(__name__)

VERDICTS_KEY, REFUSED_KEY = "_risk_verdicts", "_risk_refused"
MAX_KEPT = 200                                       # verdicts of calls stopped before their audit row

# Model-facing (English)
REFUSAL = ("the call was REFUSED by CarlEgid's action-risk check (rule {rule}: {reason}). Do not retry it nor work "
           "around it (another tool or command doing the same): do the task another way, or tell the user which "
           "action you would need and why.")


def enabled(settings: Any) -> bool:
    """agent.action_risk (off by default)."""
    return getattr(getattr(settings, "agent", None), "action_risk", False) is True


def reviewer_name(settings: Any) -> str:
    """agent.action_risk_reviewer: the small local model of the undecided requests ("" = none: they are asked)."""
    return str(getattr(getattr(settings, "agent", None), "action_risk_reviewer", "") or "").strip()


# --------------------------------------------------------------------------- #
# The action as the checks before the dialog found it
# --------------------------------------------------------------------------- #

def _targets(tool: Any, arguments: dict, context: Any) -> tuple[str, ...]:
    from engine.tools.framework.call_paths import call_target_paths

    try:
        return tuple(str(path) for path in call_target_paths(tool, arguments, context))
    except Exception as exc:                          # malformed arguments: the paths of the arguments, as written
        logger.debug("Paths of %s not read for the action-risk check: %s", tool.name, exc)
        return ()


def action_of(loop: Any, tool: Any, call: dict, paths: Any, facts: Any) -> Any:
    """The classifier's Action from the guardian's facts (mode_check.facts_of) and the call."""
    from engine.agents.loop.mode_check import EDIT_TOOLS, READ_TOOLS
    from engine.security.action_risk.model import Action, impact_view
    from engine.security.permissions.permission_rules import SHELL_TOOLS, _command_of

    ctx, arguments = loop._ctx, call["arguments"]
    shell = tool.name in SHELL_TOOLS
    file_tool = tool.name in EDIT_TOOLS or tool.name in READ_TOOLS
    annotations = getattr(tool, "annotations", None)
    return Action(
        tool=tool.name, arguments=arguments, project_root=str(ctx.project_root or ""),
        command=(_command_of(tool.name, arguments) or "") if shell else "",
        paths=() if shell else _targets(tool, arguments, ctx), impact=impact_view(getattr(paths, "impact", None)),
        interactive=facts.interactive, restricted=facts.restricted, outward=facts.outward,
        destructive=facts.destructive, destructive_hint=getattr(annotations, "destructive_hint", None) is True,
        installs=facts.installs, network=facts.network or bool(facts.hosts), git_remote=facts.git_remote,
        processes=facts.processes, rule=facts.rule, confirmation=facts.always_ask or facts.force_ask or facts.impact_ask,
        file_tool=file_tool, in_project=facts.in_project if (shell or file_tool) and ctx.project_root else None,
        actor=str(getattr(ctx, "model_name", "") or ""))


# --------------------------------------------------------------------------- #
# The verdict
# --------------------------------------------------------------------------- #

async def judge(loop: Any, tool: Any, call: dict, paths: Any, facts: Any) -> Any:
    """The verdict of this call (module docstring): rules first, the reviewer only for an undecided one."""
    from engine.security.action_risk import reviewer, rules
    from engine.security.action_risk.model import UNDECIDED, action_digest

    started = time.perf_counter()
    action = action_of(loop, tool, call, paths, facts)
    digest = action_digest(tool.name, call["arguments"])
    found = rules.classify(action)
    logger.debug("Action-risk rules for %s: %s in %.3f ms", tool.name, found.decision,
                 (time.perf_counter() - started) * 1000)
    if found.decision != UNDECIDED:
        return dataclasses.replace(found, digest=digest)
    services = loop._services
    name = reviewer_name(getattr(services, "settings", None))
    policy = getattr(getattr(services, "permissions", None), "policy_for", None)
    hosts = tuple(getattr(getattr(paths, "impact", None), "hosts", None) or ())
    packet = reviewer.packet_for(action, found, loop._public_arguments(call), digest,
                                 policy(tool.name) if callable(policy) else "ask", "auto", hosts)
    why = reviewer.eligible(found, packet, name)
    if why:
        return reviewer.fallback(why, digest, found.reason)
    answer, why = await _ask_reviewer(loop, name, reviewer.prompt(packet), reviewer.REVIEW_TIMEOUT_S)
    if answer is None:
        return reviewer.fallback(why, digest, f"{why.replace('_', ' ')}: {found.reason}")
    return reviewer.decide(packet, answer, name, action_digest(tool.name, call["arguments"]))


async def _ask_reviewer(loop: Any, name: str, text: str, timeout_s: float) -> tuple[str | None, str]:
    """(the reviewer's answer, "") or (None, why): never waits more than timeout_s, never loads over another model."""
    services = loop._services
    residency, client = getattr(services, "residency", None), getattr(services, "ollama", None)
    if residency is None or client is None:
        return None, "unavailable"
    remote = getattr(residency, "remote", None)
    if remote is not None and remote.is_remote(name):
        return None, "remote"                         # the packet never leaves this computer

    async def job():
        # No tools: the reviewer can only answer (read-only)
        return await client.chat(name, [{"role": "user", "content": text}], think=False,
                                 options={"num_predict": 60, "temperature": 0})

    async def ask() -> tuple[str | None, str]:
        if residency.holds_chat_cache(name):
            return None, "busy"
        if not (await residency.is_resident(name) or await residency.fits_alongside(name)):
            return None, "not_loaded"
        answer = await residency.side_calls.run(name, job)
        return str((answer or {}).get("content") or ""), ""
    try:
        return await asyncio.wait_for(ask(), timeout_s)
    except asyncio.CancelledError:
        raise
    except asyncio.TimeoutError:
        return None, "timeout"
    except Exception as exc:                          # a failed side call: the dialog
        logger.info("Action-risk reviewer %s: no answer (%s)", name, type(exc).__name__)
        return None, "unavailable"


# --------------------------------------------------------------------------- #
# The guardian's review, the audit and the refusal
# --------------------------------------------------------------------------- #

def _keep(loop: Any, key: str, call: dict, value: Any) -> None:
    kept = loop.__dict__.setdefault(key, {})
    kept[call.get("id")] = value
    while len(kept) > MAX_KEPT:
        kept.pop(next(iter(kept)))


async def reviewed(loop: Any, tool: Any, call: dict, paths: Any, facts: Any, review: Any) -> Any:
    """The guardian's review (guardian.Review) with the verdict applied; the verdict kept for the audit row."""
    from engine.security.action_risk.model import ALLOW, REFUSE

    try:
        found = await judge(loop, tool, call, paths, facts)
    except asyncio.CancelledError:
        raise
    except Exception as exc:                          # a classifier error never approves: the dialog
        logger.warning("Action-risk check failed for %s: %s", tool.name, exc)
        from engine.security.action_risk.reviewer import fallback
        found = fallback("error", "", type(exc).__name__)
    logger.info("Action-risk verdict for %s: %s", tool.name, found.label())
    _keep(loop, VERDICTS_KEY, call, found.label())
    review.approve = found.decision == ALLOW
    review.refuse = found.decision == REFUSE
    if review.refuse:
        _keep(loop, REFUSED_KEY, call, found)
    return review


def refusal(loop: Any, call: dict) -> ToolResult:
    """The refusal of a call the classifier refused: English for the model, the rule named for the user."""
    found = loop.__dict__.get(REFUSED_KEY, {}).pop(call.get("id"), None)
    rule, reason = (found.rule, found.reason) if found is not None else ("?", "")
    result = ToolResult.failure(REFUSAL.format(rule=rule, reason=reason))
    result.display_output = msg("Refused by the action-risk check ({rule}): {reason}", rule=rule, reason=reason)
    return result
