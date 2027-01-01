"""
Named permission modes of a chat (Claude Code's Shift+Tab modes) mapped onto CarlEgid's existing switches, and the
named permission profiles of agent.permission_profiles.

  ask           the default: every tool's policy, the rules, the grants and the dialogs exactly as before
  accept_edits  as ask, and a FILE EDIT OR CREATION INSIDE THE CHAT'S PROJECT runs without a dialog (accepts_edit):
                the file editors (Claude Code's Edit set) whose every path is inside the project, and a shell line
                made only of mkdir / touch / cp / mv whose impact stays inside the project. It is a permission rule's
                allow, no more: it never skips a dialog that always asks (outward, hardware D64 / D65, installs,
                repeated or confidential actions, external-content caution), a forced one (sensitive files), an impact
                category that asks, a path or permission rule, the destructive guard's explicit confirmation (rm,
                trash, an overwrite: deletes ALWAYS confirm; D67 dynamic programs), a network user's limits or the
                sandbox. Only in a turn with a person at the window (never automations, channels, sub-agents)
  plan          the "Plan first" switch (conversation.plan_mode): read-only tools, the answer is a plan to approve
  full          the per-chat "Approve everything" (full access): outward actions, installs, destructive actions,
                hardware and ask rules still ask, by design; never remembered with the chat (as before), owner only
  auto          Claude Code's Auto mode, only with agent.auto_mode on (off by default): the permission guardian
                (guardian.py) runs at level auto for this chat, approving by itself only the low-risk, reversible,
                in-project requests; everything else gets the dialog as in ask. Remembered with the chat; with
                agent.auto_mode off it is neither offered nor accepted and a chat left in auto runs as ask

Storage: plan stays conversation.plan_mode; conversations.permission_mode keeps the chat's ask / accept_edits (the
mode under plan; full is held by the client and sent with each turn). A network user's turn is ask or plan.

Profiles (agent.permission_profiles {name: {mode, allow, deny, ask, description}}): chosen per chat (the chat's
toolbox "permission_profile") or per project (the project's toolbox), the chat's choice first. Their rules are layered
after the settings' rules (rule_sources.py, source "profile <name>"); their mode (ask / accept_edits / plan; never
full, which is never remembered) is the mode a new chat starts with and the mode set when the profile is chosen.
"""

from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from engine.core.service_views import ConversationStorage

logger = logging.getLogger(__name__)

ASK, ACCEPT_EDITS, PLAN, FULL, AUTO = "ask", "accept_edits", "plan", "full", "auto"
MODES = (ASK, ACCEPT_EDITS, PLAN, FULL, AUTO)           # the order Shift+Tab cycles them (Claude Code's: auto last)
STORED_MODES = (ASK, ACCEPT_EDITS, AUTO)                # conversations.permission_mode
RESTRICTED_MODES = (ASK, PLAN)                          # a network user's turn
PROFILE_MODES = (ASK, ACCEPT_EDITS, PLAN)
PROFILE_KEY = "permission_profile"                      # inside a chat's / project's toolbox JSON
FILE_OP_PROGRAMS = frozenset({"mkdir", "touch", "cp", "mv"})   # accept_edits: creation / copy / rename, never a delete


# --------------------------------------------------------------------------- #
# Modes
# --------------------------------------------------------------------------- #

def auto_enabled(settings: Any) -> bool:
    """agent.auto_mode: the mode "auto" is offered and accepted (off by default)."""
    return getattr(getattr(settings, "agent", None), "auto_mode", False) is True


def offered(settings: Any) -> list[str]:
    """The modes the clients may offer, in Shift+Tab order ("auto" only with agent.auto_mode on)."""
    return [mode for mode in MODES if mode != AUTO or auto_enabled(settings)]


def normalise(mode: Any) -> str | None:
    """A known mode name ("acceptEdits" and "default" accepted as Claude Code writes them), else None."""
    if not isinstance(mode, str):
        return None
    text = mode.strip().lower().replace("-", "_")
    text = {"acceptedits": ACCEPT_EDITS, "default": ASK, "bypass": FULL, "bypasspermissions": FULL}.get(text, text)
    return text if text in MODES else None


def public_mode(conversation: dict | None, auto_on: bool = True) -> str:
    """The chat's mode as the clients show it: plan when its plan switch is on, else its stored mode (a stored auto
    reads as ask when agent.auto_mode is off: auto_on False)."""
    if not conversation:
        return ASK
    if conversation.get("plan_mode"):
        return PLAN
    stored = conversation.get("permission_mode")
    if stored == AUTO and not auto_on:
        return ASK
    return stored if stored in STORED_MODES else ASK


@dataclass
class TurnMode:
    """The mode one turn runs with and the switches it sets."""
    mode: str
    plan_mode: bool
    full_access: bool
    accept_edits: bool
    stored: str                       # written to conversations.permission_mode
    auto: bool = False                # the guardian at level auto for this chat (agent.auto_mode on)


def turn_mode(request: Any, conversation: dict, created: bool, profile: "PermissionProfile | None",
              full_blocked: bool, auto_on: bool = False) -> TurnMode:
    """
    The turn's mode: the request's permission_mode when it sends one, else the legacy switches (plan_mode,
    full_access) over the chat's stored mode. A new chat that asks nothing special starts in its profile's mode. A
    network user's turn is ask or plan; a project preset that ignores "approve all" also ignores accept_edits and
    auto. auto_on: agent.auto_mode (off: a request or a chat left in auto runs as ask).
    """
    wanted = normalise(getattr(request, "permission_mode", None))
    previous = conversation.get("permission_mode")
    if wanted is None:                                    # an older client: its two switches, as before
        wanted = PLAN if request.plan_mode else FULL if request.full_access else (
            previous if previous in STORED_MODES else ASK)
    if created and wanted == ASK and profile is not None:
        wanted = profile.mode
    if request.restricted and wanted not in RESTRICTED_MODES:
        wanted = ASK
    if full_blocked and wanted in (FULL, ACCEPT_EDITS, AUTO):
        wanted = ASK
    if wanted == AUTO and not auto_on:
        wanted = ASK
    if previous == AUTO and not auto_on:
        previous = ASK
    stored = wanted if wanted in STORED_MODES else previous if previous in STORED_MODES else ASK
    return TurnMode(wanted, wanted == PLAN, wanted == FULL, wanted == ACCEPT_EDITS, stored, auto=wanted == AUTO)


def inside(path: Path | str, root: Path | str) -> bool:
    """The real path is the root or below it."""
    real, base = os.path.realpath(path), os.path.realpath(root)
    return real == base or real.startswith(base.rstrip(os.sep) + os.sep)


# --------------------------------------------------------------------------- #
# Profiles
# --------------------------------------------------------------------------- #

@dataclass(frozen=True)
class PermissionProfile:
    name: str
    mode: str = ASK
    rules: dict[str, list[str]] = field(default_factory=dict)      # {allow, deny, ask}
    description: str = ""

    def public(self) -> dict[str, Any]:
        return {"name": self.name, "mode": self.mode, "description": self.description,
                **{effect: list(self.rules.get(effect, [])) for effect in ("allow", "deny", "ask")}}


def profiles(settings: Any, problems: list[str] | None = None) -> dict[str, PermissionProfile]:
    """agent.permission_profiles, read leniently: a mode not allowed in a profile reads as ask (with a problem)."""
    raw = getattr(getattr(settings, "agent", None), "permission_profiles", None)
    found: dict[str, PermissionProfile] = {}
    for name, values in (raw.items() if isinstance(raw, dict) else ()):
        if not isinstance(values, dict) or not str(name).strip():
            continue
        mode = normalise(values.get("mode")) or ASK
        if mode not in PROFILE_MODES:
            if problems is not None:
                problems.append(f"profile {name}: mode {mode} cannot be a profile's (never remembered), ask used")
            mode = ASK
        rules = {effect: list(values.get(effect) or []) for effect in ("allow", "deny", "ask")
                 if isinstance(values.get(effect) or [], list)}
        found[str(name)] = PermissionProfile(str(name), mode, rules, str(values.get("description") or ""))
    return found


def toolbox_profile(raw: Any) -> str:
    """The "permission_profile" of a stored toolbox (JSON text or dict), "" when it has none."""
    if isinstance(raw, str):
        try:
            raw = json.loads(raw) if raw.strip() else None
        except ValueError:
            return ""
    value = raw.get(PROFILE_KEY) if isinstance(raw, dict) else None
    return value.strip() if isinstance(value, str) else ""


def with_profile(raw: Any, name: str) -> str:
    """The toolbox JSON with its permission_profile set ("" removes it); "" when nothing is left."""
    try:
        toolbox = json.loads(raw) if isinstance(raw, str) and raw.strip() else dict(raw or {})
    except (TypeError, ValueError):
        toolbox = {}
    toolbox = toolbox if isinstance(toolbox, dict) else {}
    toolbox.pop(PROFILE_KEY, None)
    if name:
        toolbox[PROFILE_KEY] = name
    return json.dumps(toolbox, sort_keys=True) if any(toolbox.values()) else ""


def chosen_profile(services: ConversationStorage, conversation: dict | None) -> tuple[str, str]:
    """(name, "chat" | "project") of the profile the chat uses, ("", "") for none."""
    if not conversation:
        return "", ""
    name = toolbox_profile(conversation.get("toolbox"))
    if name:
        return name, "chat"
    try:
        project_id = conversation.get("project_id")
        project = services.projects.get(project_id) if project_id else None
    except Exception as exc:                                  # a lookup problem never blocks a turn
        logger.debug("Project not read for the permission profile: %s", exc)
        project = None
    name = toolbox_profile(project.get("toolbox")) if project else ""
    return (name, "project") if name else ("", "")


def profile_for(services: ConversationStorage, conversation: dict | None) -> PermissionProfile | None:
    """The profile the chat uses (None: none chosen, or a name the settings no longer define)."""
    name, _ = chosen_profile(services, conversation)
    return profiles(getattr(services, "settings", None)).get(name) if name else None
