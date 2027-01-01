"""
The user's permission rules by tool and command (engine/security/permissions/permission_rules.py) in the agent loop.

  deny   absolute: the call is refused before anything else asks, with a message naming the rule (to the model and,
         as the result shown, to the user); a whole-tool deny also takes the tool out of the turn's list
         (rule_sources.without_denied_tools), so the model does not waste calls on it
  ask    the dialog EVERY time (always_ask: full access, "always allow" and the grants do not skip it), naming the rule
  allow  skips the normal dialog like an "allow" path rule. It NEVER bypasses: a dialog that always asks (outward
         actions - push, PR, email: agent.confirm_external_actions has no rule exception, so they keep asking -, the
         hardware dialogs of D64 / D65, package installs, a repeated or confidential action, external-content
         caution), a forced confirmation (sensitive files), an impact category that asks (network, outside paths,
         git remotes), the destructive guard's explicit confirmation (it runs inside the tool, D67 dynamic programs
         included), a path rule that asks, a network user's restrictions (their allow rules are dropped) or the sandbox.

Every automatic decision goes into the audit log with what made it (S2, docs/SDK_PLAN.md section 4): note() keeps the
label of a call (audit_label: the rule and its source, a script's callback, the user, a grant; with_verdict adds the
action-risk classifier's verdict) and the loop's _record_audit writes it as decided_by.
"""

from __future__ import annotations

import logging
from typing import Any

from engine.core.i18n import msg
from engine.security.permissions.permission_manager import RULE_ALLOW
from engine.security.permissions.permission_rules import ALLOW, ASK, DENY, LEARNED_SOURCE, RuleDecision, decide
from engine.tools.framework.base import ToolResult

logger = logging.getLogger(__name__)

# Model-facing (English): a call refused by the user's deny rule
DENY_REFUSAL = ("the call was REFUSED by the user's permission rule {rule} (from {source}). Do not retry it nor work "
                "around it (another tool or another command doing the same): do the task another way, or tell the "
                "user which action you would need.")


def decision_for(loop: Any, tool: Any, arguments: dict) -> RuleDecision | None:
    """The rule that decides this call (None: the existing policy). An evaluation error fails closed on deny rules."""
    from engine.security.permissions.rule_sources import rules_for

    try:
        ruleset = rules_for(loop._services, loop._ctx)
    except Exception as exc:                              # the rules are read from settings / files: never crash a turn
        logger.warning("Permission rules not read: %s", exc)
        return None
    if not ruleset:
        return None
    try:
        decision = decide(ruleset, tool, arguments, loop._ctx)
        if decision is not None and decision.rule.source.startswith(LEARNED_SOURCE):
            from engine.memory.rule_hooks.enforce import note_fired
            note_fired(loop, decision.rule, arguments)    # a learned rule's guard fired (SG-5)
        return decision
    except Exception as exc:
        logger.warning("Permission rules not evaluated for %s: %s", tool.name, exc)
        denial = next((rule for rule in ruleset.of(DENY) if rule.reaches(tool.name)), None)
        return RuleDecision(DENY, denial) if denial is not None else None


def refusal(decision: RuleDecision) -> ToolResult:
    """The refusal of a deny rule: English for the model, the rule named for the user."""
    result = ToolResult.failure(DENY_REFUSAL.format(rule=decision.rule.text, source=decision.rule.source))
    result.display_output = msg("Refused by the permission rule {rule} ({source}).", rule=decision.rule.text,
                                source=decision.rule.source)
    return result


def request_options(decision: RuleDecision | None, always_ask: bool, warning: str,
                    rule_action: str | None) -> tuple[bool, str, str | None, dict | None]:
    """
    (always_ask, warning, rule_action, extra) of the permission request once the rules have spoken. An ask rule asks
    every time and names itself in the dialog; an allow rule is an "allow" outcome only where nothing else asks.
    """
    if decision is None:
        return always_ask, warning, rule_action, None
    shown = {"permission_rule": {**decision.rule.public(), "decided": decision.effect}}
    if decision.effect == ASK:
        notice = msg("The permission rule {rule} ({source}) asks for your confirmation every time.",
                     rule=decision.rule.text, source=decision.rule.source)
        return True, (f"{notice}\n\n{warning}" if warning else notice), rule_action, shown
    if decision.effect == ALLOW and not always_ask and rule_action is None:
        return always_ask, warning, RULE_ALLOW, shown
    return always_ask, warning, rule_action, None


def runs_without_dialog(decision: RuleDecision | None) -> bool | None:
    """For the parallel check of read-only calls: True / False when the rules settle it, None to keep checking."""
    if decision is None:
        return None
    if decision.effect == DENY:
        return True                                       # refused without asking
    if decision.effect == ASK:
        return False
    return None                                           # an allow still meets the other checks


# -- the audit of every automatic decision (S2) ------------------------------------------------------------------------

# Who settled a permission request (PermissionManager.request report["by"]) as the audit log says it
SETTLED_BY = {"script": "script callback", "user": "user", "hook": "hook", "full_access": "full access",
              "chat_grant": "chat grant", "scope_grant": "scope grant", "tool": "the tool's own confirmation",
              "impact_grants": "impact grants", "guard": "the destructive guard", "guardian": "permission guardian",
              "action_risk": "action-risk check", "expired": "expired (denied)", "stopped": "stopped (denied)"}


def audit_label(decision: RuleDecision | None, by: str = "", path_action: str | None = None,
                edit_mode: bool = False) -> str | None:
    """
    What settled a call, for the audit log: "deny rule Bash(rm *) (this request)", "allow rule ... (settings)",
    "ask rule ... -> script callback", "accept_edits mode", "path rule", "user", "chat grant"... None: nothing did.
    """
    rule = decision.label if decision is not None else ""
    if decision is not None and decision.effect == DENY:
        return f"deny rule {rule}"
    if by == "rule":
        if edit_mode:
            return "accept_edits mode"
        if path_action:
            return "path rule"
        return f"allow rule {rule}" if decision is not None and decision.effect == ALLOW else "rule"
    who = SETTLED_BY.get(by, by.replace("_", " ")) if by else ""
    if decision is not None and decision.effect == ASK:
        return f"ask rule {rule} -> {who}" if who else f"ask rule {rule}"
    return who or None


def note(loop: Any, call: dict, label: str | None) -> None:
    """Keeps the label of this call for its audit row (read once by _record_audit)."""
    if label:
        loop.__dict__.setdefault("_decided_by", {})[call.get("id")] = label


def taken(loop: Any, call: dict) -> str | None:
    """The label noted for this call (removed: one audit row per call)."""
    return loop.__dict__.get("_decided_by", {}).pop(call.get("id"), None)


def with_verdict(loop: Any, call: dict, label: str | None) -> str | None:
    """The label with the action-risk verdict of this call (agent.action_risk, risk_check.py) when one was given."""
    verdicts = loop.__dict__.get("_risk_verdicts")
    found = verdicts.pop(call.get("id"), None) if verdicts else None
    if not found:
        return label
    return f"{label}; {found}" if label else found
