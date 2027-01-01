"""
CarlEgid's own folders are never written by the agent's file tools.

The installation folder (code, configuration, benchmark fixtures...) and the data folder (database, memories, secrets,
other chats' files) belong to CarlEgid itself. An agent working on a user's project must not change them by accident:
during a benchmark run the agent found the ORIGINAL task fixtures under the installation folder and edited them
instead of its working copy (the file tools run on the host, and "approve all" let the writes through).

Allowed even inside those folders:
  - the chat's own working folder (data/workspace/<chat>: scripts, outputs, scratch experiments);
  - the project the user opened in the chat (e.g. CarlEgid itself, opened on purpose to work on it).
Everything else inside them is refused, whatever the permission mode: the refusal is a fact about the path, not a
permission the user could grant by mistake with "approve all".

The same check refuses what the turn's request said not to change ("non toccare i test", "without changing b.py"):
the globs of engine/coding/workspace/request_protections.py on the ToolContext (`request_protected`), project files.

  write_problem(path, context) -> str | None     reason to refuse (None = allowed), for the tools' own messages
  ensure_writable(path, context)                 raises ProtectedPathError (the last line of defence: restore points)
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from engine.tools.framework.base import ToolContext

REFUSAL = ("{path} is inside CarlEgid's own {area} folder, which the agent never changes (CarlEgid's code, configuration, "
           "data and benchmark fixtures). Work on the files of the open project or of the chat's working folder; "
           "to change CarlEgid itself the user opens its folder as the project of the chat.")


class ProtectedPathError(PermissionError):
    """A write into CarlEgid's own folders that no permission can allow."""


def _inside(path: Path, root: Path | None) -> bool:
    if root is None:
        return False
    try:
        return path.is_relative_to(root.resolve())
    except (OSError, ValueError):
        return False


def protected_roots(context: "ToolContext") -> list[tuple[str, Path]]:
    """
    (area, folder) pairs of CarlEgid itself: the installation folder and the data folder (which may live elsewhere).
    """
    from engine.core.settings import PROJECT_ROOT

    roots = [("installation", PROJECT_ROOT.resolve())]
    settings = getattr(getattr(context, "services", None), "settings", None)
    data_dir = getattr(getattr(settings, "paths", None), "data_dir", None)
    if str(data_dir or "").strip():
        resolved = Path(data_dir).expanduser().resolve()
        if not any(resolved.is_relative_to(root) for _, root in roots):
            roots.append(("data", resolved))
    return roots


def write_problem(path: Path | str, context: "ToolContext") -> str | None:
    """Why the agent may not write `path` (None = it may, as far as CarlEgid's own folders are concerned)."""
    try:
        target = Path(path).expanduser().resolve()
    except (OSError, RuntimeError):
        return None
    if getattr(context, "request_protected", None):        # what the request said not to change (G1.6)
        from engine.coding.workspace.request_protections import write_refusal
        refusal = write_refusal(target, context)
        if refusal:
            return refusal
    workspace = getattr(context, "workspace", None)
    if _inside(target, workspace) or _inside(target, getattr(context, "project_root", None)):
        return None
    if any(_inside(target, root) for root in getattr(context, "extra_roots", None) or ()):
        return None                                       # a folder added with /add-dir: as the open project
    for area, root in protected_roots(context):
        if target == root or target.is_relative_to(root):
            return REFUSAL.format(path=target, area=area)
    return None


def ensure_writable(path: Path | str, context: "ToolContext") -> None:
    problem = write_problem(path, context)
    if problem:
        raise ProtectedPathError(problem)
