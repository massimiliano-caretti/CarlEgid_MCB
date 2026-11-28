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
