"""
The risk tier of a permission request relayed to a channel (approval_relay.py), for the friction of its buttons:

  low     a reader, or a file editor whose every path is inside the task's folder: one tap approves
  medium  commands, writes / reads / deletes outside the folder, the network, anything not known to be reversible,
          a request after content read from the web: the first tap shows what it does, a second "Confirm" approves
  high    the permission guardian's high tier (destructive, outward, installs, sudo, git remotes): no Approve button,
          it can be approved only on the PC

The tier is the permission guardian's own (engine/security/permissions/guardian.py, assess()) computed from the facts
the request carries (its tool, arguments, impact categories, destructive preview, warning); when the request also
carries the guardian's review, the higher of the two wins. Unknown or unreadable means medium or more, never low.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path

from engine.security.permissions import guardian
from engine.security.permissions.permission_rules import ALIASES, SHELL_TOOLS

logger = logging.getLogger(__name__)

LOW, MEDIUM, HIGH = guardian.LOW, guardian.MEDIUM, guardian.HIGH
ORDER = (LOW, MEDIUM, HIGH)
EDIT_TOOLS = frozenset(ALIASES["Edit"])
READ_TOOLS = frozenset(ALIASES["Read"])
PATH_KEYS = ("path", "file_path", "file", "source", "destination", "target", "directory", "notebook_path")
OUTSIDE_CATEGORIES = frozenset({"file_write", "file_read_outside", "delete"})
DETAIL_CHARS = 700
SNIPPET_CHARS = 200


def _paths(arguments: dict) -> list[str]:
    found: list[str] = []
    for key in PATH_KEYS:
        value = arguments.get(key)
        if isinstance(value, str) and value.strip():
            found.append(value.strip())
    for value in arguments.get("paths") or []:
        if isinstance(value, str) and value.strip():
            found.append(value.strip())
    return found


def _inside(paths: list[str], folder: Path | None) -> bool:
    """Every path inside the task's folder (relative paths count from it); no folder or no path: not inside."""
    from engine.security.permissions.permission_modes import inside

    if folder is None or not paths:
        return False
    return all(inside(os.path.join(folder, os.path.expanduser(path)), folder) for path in paths)


def _destructive(tool: str, arguments: dict) -> bool:
    from engine.security.guards.destructive_guard import is_candidate

    try:
        return is_candidate(tool, arguments)
    except Exception:                                 # unsure: treated as destructive
        return True


def facts_of(event: dict, folder: Path | None) -> guardian.GuardianFacts:
    """The guardian's facts as far as the request shows them (an unattended turn: interactive is False)."""
    from engine.security.permissions.permission_manager import EXTERNAL_TOOLS, INSTALL_FIELD

    tool = str(event.get("tool") or "")
    arguments = event.get("arguments") if isinstance(event.get("arguments"), dict) else {}
    impact = event.get("impact") if isinstance(event.get("impact"), dict) else {}
    ask = {str(category) for category in impact.get("ask") or []}
    facts = guardian.GuardianFacts(
        tool=tool, outward=tool in EXTERNAL_TOOLS,
        destructive=bool(event.get("destructive")) or _destructive(tool, arguments),
        installs=bool(event.get(INSTALL_FIELD)) or "package_install" in ask or tool == "install_package",
        network="network" in ask or bool(impact.get("network")), hosts=[str(h) for h in impact.get("hosts") or []],
        git_remote="git_remote" in ask, processes="process_control" in ask, dynamic="no_sandbox" in ask,
        always_ask=bool(event.get("warning")), impact_ask=bool(ask))
    if tool in EDIT_TOOLS or tool in READ_TOOLS:
        facts.in_project = _inside(_paths(arguments), folder) and not ask & OUTSIDE_CATEGORIES
        facts.reversible = True
    return facts                                      # shell lines and every other tool: not known reversible


def risk_of(event: dict, folder: Path | None) -> str:
    """low | medium | high of a permission request event (see the module docstring)."""
    try:
        risk = guardian.assess(facts_of(event, folder), guardian.ADVISE).risk
    except Exception as exc:                          # unreadable request: the PC decides
        logger.warning("Approval risk not judged (%s): high", exc)
        return HIGH
    review = event.get("guardian") if isinstance(event.get("guardian"), dict) else {}
    if review.get("risk") in ORDER:
        risk = max(risk, review["risk"], key=ORDER.index)
    return risk


def detail_of(event: dict) -> str:
    """What the action does, shown before the second tap: the command, or the paths and the change."""
    arguments = event.get("arguments") if isinstance(event.get("arguments"), dict) else {}
    tool = str(event.get("tool") or "")
    lines: list[str] = []
    command = arguments.get("command") or arguments.get("code") or arguments.get("script")
    if isinstance(command, str) and command.strip():
        lines.append(f"$ {command.strip()}" if tool in SHELL_TOOLS else command.strip())
    else:
        lines += _paths(arguments)
        old = arguments.get("old_text") or arguments.get("old_string")
        new = arguments.get("new_text") or arguments.get("new_string") or arguments.get("content")
        if isinstance(old, str) and old:
            lines.append("- " + old[:SNIPPET_CHARS])
        if isinstance(new, str) and new:
            lines.append("+ " + new[:SNIPPET_CHARS])
    impact = event.get("impact") if isinstance(event.get("impact"), dict) else {}
    for key in ("writes_outside", "deletes_outside", "reads_outside", "hosts"):
        values = [str(value) for value in impact.get(key) or []][:3]
        if values:
            lines.append(f"{key}: {', '.join(values)}")
    text = "\n".join(lines) or str(event.get("summary") or tool)
    return text if len(text) <= DETAIL_CHARS else text[:DETAIL_CHARS - 1] + "…"
