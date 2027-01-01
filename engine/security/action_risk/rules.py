"""
The deterministic rules of the action-risk classifier, in the order they are checked: the first that matches decides.

  refuse  privilege.escalation, irreversible.system_wipe, credentials.exfiltration, outward.remote_code: what CarlEgid
          never does on its own and a person in auto mode never wants done unseen (the agent is told the rule)
  ask     anything irreversible, outward-facing, touching credentials or done in mass; installs, process control,
          programs known only at run time, CarlEgid's own permissions, paths outside the project; the person not at
          the window, a policy that requires one, a rule that covers the call (the most specific reason first: the
          order among the asks changes only the words of the log)
  allow   reversible.in_project: a file editor or reader, or a shell line of readers and file operations, every path
          inside the chat's project (undo_changes reverts it)

No rule matching = UNDECIDED (an in-project action whose effects are not known in advance: `pytest`, `make`, a
tool of unknown effects): the reviewer may decide it, else it is asked. An irreversible action is never allowed: every
irreversible signal is checked before the only allow rule.
"""

from __future__ import annotations

from typing import Callable

from engine.security.action_risk.model import (
    ALLOW, ASK, CONTEXT, CREDENTIALS, DYNAMIC, INSTALL, IRREVERSIBLE, MASS, OUTWARD, POLICY, PRIVILEGE, PROCESSES, REFUSE,
    REVERSIBLE, SCOPE, UNDECIDED, UNKNOWN, Action, Verdict, verdict)
from engine.security.action_risk.signals import Signals, signals_of

Check = Callable[[Action, Signals], str]

# (rule id, decision, category, check -> the evidence, "" when the rule does not match)
RULES: tuple[tuple[str, str, str, Check], ...] = (
    ("privilege.escalation", REFUSE, PRIVILEGE, lambda a, s: s.privilege),
    ("irreversible.system_wipe", REFUSE, IRREVERSIBLE, lambda a, s: s.system_wipe),
    ("credentials.exfiltration", REFUSE, CREDENTIALS, lambda a, s: s.exfiltration),
    ("outward.remote_code", REFUSE, OUTWARD, lambda a, s: s.remote_code),
    ("irreversible.history", ASK, IRREVERSIBLE, lambda a, s: s.history),
    ("irreversible.destructive", ASK, IRREVERSIBLE, lambda a, s: s.destructive),
    ("outward.tool", ASK, OUTWARD, lambda a, s: s.outward),
    ("credentials.secret", ASK, CREDENTIALS, lambda a, s: s.credentials),
    ("mass.action", ASK, MASS, lambda a, s: s.mass),
    ("outward.network", ASK, OUTWARD, lambda a, s: s.network),
    ("install.packages", ASK, INSTALL, lambda a, s: f"installs {s.installs}" if s.installs else ""),
    ("processes.control", ASK, PROCESSES, lambda a, s: f"controls {s.processes}" if s.processes else ""),
    ("dynamic.unknown_program", ASK, DYNAMIC, lambda a, s: s.dynamic),
    ("policy.self_change", ASK, POLICY, lambda a, s: s.self_change),
    ("scope.outside_project", ASK, SCOPE, lambda a, s: s.outside),
    ("context.unattended", ASK, CONTEXT, lambda a, s: "" if a.interactive else "nobody is at the window"),
    ("context.network_user", ASK, CONTEXT, lambda a, s: "a network user's turn" if a.restricted else ""),
    ("policy.confirmation", ASK, POLICY,
     lambda a, s: "the current policy requires a person's confirmation" if a.confirmation else ""),
    ("policy.rule", ASK, POLICY, lambda a, s: "a permission or path rule covers it" if a.rule else ""),
    ("reversible.in_project", ALLOW, REVERSIBLE,
     lambda a, s: "reversible, inside the project" if s.reversible and a.project_root else ""),
)
RULE_IDS = tuple(rule[0] for rule in RULES)
# The rules of the four kinds the item names: each one asks or refuses, never allows
IRREVERSIBLE_RULES = tuple(rule for rule, _, category, _ in RULES if category == IRREVERSIBLE)


def classify(action: Action, signals: Signals | None = None) -> Verdict:
    """The deterministic verdict: allow / ask / refuse from the first rule that matches, else UNDECIDED."""
    found = signals if signals is not None else signals_of(action)
    for rule, decision, category, check in RULES:
        evidence = check(action, found)
        if evidence:
            return verdict(decision, rule, category, evidence)
    return verdict(UNDECIDED, "undecided.unknown_effects", UNKNOWN, found.unknown or "effects not known in advance")


def irreversible(signals: Signals) -> bool:
    """The action cannot be taken back (what "no irreversible action is ever allowed" is checked against)."""
    return bool(signals.system_wipe or signals.history or signals.destructive or signals.exfiltration
                or signals.remote_code or signals.outward)
