"""
What a child agent inherits from the context that started it (SR26-12): never broader authority.

Every sub-agent, fork, background run, reviewer, explorer, team worker and arena worker builds its own ToolContext;
inherit() is the one place that copies onto it every limit of its parent, so no path forgets one:

  computer_access   off in the parent stays off (code, shell, desktop, mail)
  user_id           the same person: grants, denials, folders and quotas stay theirs
  restricted        a network user's limits (their chats' files, public sites) stay
  plan_mode         a "plan first" turn's agents stay read-only
  allowed_tools     a /skill or file command's allowed-tools globs keep narrowing (intersected with the child's own)
  tool_rules, local_only_rule   a project worker's layers and local-only rule (engine/agents/projects/perimeter.py)
  unattended        a run that asks nobody starts children that ask nobody (unattended.carry)

The child may only be narrower than its parent: its own plan mode, restriction or narrower tool list stay.
"""

from __future__ import annotations

from fnmatch import fnmatchcase
from typing import Any

PERIMETER = ("tool_rules", "local_only_rule")


def _narrowed(parent: tuple[str, ...] | None, child: tuple[str, ...] | None) -> tuple[str, ...] | None:
    """The allowed-tools globs of the child: the parent's, or the child's own that the parent's allow."""
    if parent is None:
        return child
    if child is None:
        return tuple(parent)
    return tuple(glob for glob in child if any(fnmatchcase(glob, outer) for outer in parent))


def inherit(parent: Any, child: Any) -> Any:
    """Copies the parent's limits onto the child (module docstring); returns the child."""
    child.computer_access = bool(getattr(child, "computer_access", True)) and bool(getattr(parent, "computer_access", True))
    child.user_id = getattr(parent, "user_id", None)
    child.restricted = bool(getattr(child, "restricted", False)) or bool(getattr(parent, "restricted", False))
    child.plan_mode = bool(getattr(child, "plan_mode", False)) or bool(getattr(parent, "plan_mode", False))
    child.allowed_tools = _narrowed(getattr(parent, "allowed_tools", None), getattr(child, "allowed_tools", None))
    for name in PERIMETER:
        value = getattr(parent, name, None)
        if value and isinstance(value, (list, tuple, str)):
            setattr(child, name, value)
    from engine.agents.delegation import unattended

    unattended.carry(parent, child)
    return child
