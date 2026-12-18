"""
Settings of the permission rules by tool and command pattern (engine/security/permissions/permission_rules.py). A base
class of AgentSettings (agent.py), so they are read as `settings.agent.<name>` like every other agent setting.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class PermissionRuleSettings:
    # permission_rules: {allow: [...], deny: [...], ask: [...]} of entries "Tool" or "Tool(specifier)" in the format of
    # Claude Code's settings.json ("Bash(npm test:*)", "Read(src/**)", "WebFetch", "mcp__github"), merged with the
    # rules of the chat's project (project dialog, CarlEgid.md front matter, .claude/settings.json). deny > ask >
    # allow > the tool policies of agent.permissions; an allow never skips the destructive, outward, install or
    # hardware confirmations. Empty = no rule (unchanged)
    permission_rules: dict[str, Any] = field(default_factory=dict)
    # permission_profiles: {name: {mode, allow, deny, ask, description}}: named permission profiles chosen per chat or
    # per project (engine/security/permissions/permission_modes.py). mode: ask | accept_edits | plan (never full, which
    # is never remembered); the rules are layered after permission_rules. {} = none (unchanged)
    permission_profiles: dict[str, Any] = field(default_factory=dict)
    # permission_guardian: off | advise | auto (engine/security/permissions/guardian.py). advise = a one-line risk
    # assessment in the permission dialog; auto = it also approves the low-risk, reversible, in-project requests (never
    # outward, destructive, installs, sudo, network, rules, D65 / D67, network users or unattended turns). off = as before
    permission_guardian: str = "off"
    # auto_mode: offers the chat permission mode "auto" (Claude Code's Auto mode): in a chat set to auto, the permission
    # guardian runs at level auto for that chat only, whatever permission_guardian says (it approves by itself only the
    # low-risk, reversible, in-project requests; everything else still gets the dialog). false = the mode is neither
    # offered nor accepted, a chat left in auto runs as ask (as before)
    auto_mode: bool = False
    # action_risk: the action-risk classifier (engine/security/action_risk/) decides for the guardian at level auto:
    # allow / ask / refuse from deterministic rules (irreversible, outward, credentials, mass actions...), an undecided
    # request reviewed by action_risk_reviewer; every verdict in the audit log. false = the guardian as before
    action_risk: bool = False
    # action_risk_reviewer: the small LOCAL model that reviews the requests no rule decides (read-only, no tools; used
    # only when loaded or loadable without evicting a model, never the acting model). "" = none: they are asked
    action_risk_reviewer: str = ""
    # denial_memory: what the user denied in a permission dialog (the files written / deleted, the command, the host, the
    # call) is refused without a new dialog for the rest of the turn, whatever tool tries it again
    # (engine/security/permissions/denial_memory.py); false = a new dialog every time, as before
    denial_memory: bool = True
    # mandate_check: at the moment of a sensitive action (a write outside the project and the chat folders, a downloaded
    # program run, data sent off this computer, a credential file) a target the user did not name in this turn but a
    # tool result did (a page, a mail, a document) ALWAYS asks, naming that source; away mode holds it, an unattended
    # run refuses it (engine/agents/loop/mandate_check.py, SEC-16a). false = the permission step as before
    mandate_check: bool = True
