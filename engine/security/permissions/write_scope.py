"""
Write scope of coding turns (setting agent.write_scope).

In a coding turn with an open project the files CarlEgid writes belong in the open project (and the folders added
with /add-dir) or in the chat's working folder: outputs/ for files meant for the user, scratch/ for experiments.

  project (default)   a write, edit or patch, or a command / script that would create or change a file ANYWHERE
                      else, is REFUSED without a dialog; the refusal names the project root and where files for the
                      user go, so a model that concluded "the project is elsewhere" is put back on track
  ask                 the permission dialog of today for writes outside those folders

Whatever the mode, CarlEgid's own repository (the folder this code runs from) and its data folder are never written
in a coding turn unless they ARE the open project: a model that finds a copy of the project inside CarlEgid's tree
(a benchmark fixture, a cached checkout) and edits it there gets the refusal in `ask` mode too. The data folder
(memories, the persons, the databases) stays refused even when CarlEgid's repository is the open project; only the
chat's own working folder inside it is writable.

The model cannot make CarlEgid's folders the project by itself either (open_project_refusal, used by open_project):
on 2026-11-08 a chat refused three times on CarlEgid_MCB/ opened it as the project and then copied a file there with
`cp ... .`. Moving from the project the user opened to CarlEgid's repository is refused; its data folder is never a
project; with no project open the repository still goes through open_project's confirmation dialog (the owner may
work on CarlEgid itself).

Turns without an open project (the code lives in the chat's working folder) and conversation turns are unchanged:
the check is called by the permission step of the agent loop (engine/agents/loop/tools.py) only for coding turns
with a project. The judgement reuses the impact of shell / Python calls (engine/security/permissions/impact/) and
the target paths of the write tools; writes into the temp folders stay allowed (the sandbox gives a private /tmp).
"""

from __future__ import annotations

import asyncio
import logging
import os
from pathlib import Path
from typing import TYPE_CHECKING, Any

from engine.core.service_views import SettingsView
from engine.core.settings.config_files import PROJECT_ROOT
from engine.tools.framework.base import PATH_SCOPE_WRITE

if TYPE_CHECKING:
    from engine.tools.framework.base import Tool, ToolContext

logger = logging.getLogger(__name__)

SCOPE_PROJECT = "project"
SCOPE_ASK = "ask"
REPO_ROOT = PROJECT_ROOT                        # CarlEgid's own repository (tests point it elsewhere)

REFUSAL = (
    "write refused: {path} is outside the open project and the chat's working folder. In this coding turn the files "
    "belong in the open project, {root} (relative paths start there; do not look for the project elsewhere), and the "
    "files meant for the user go to {outputs} (outputs/ of the working folder). Do not retry this path: use one of "
    "those folders.")
OWN_FOLDER_REFUSAL = (
    "write refused: {path} is inside CarlEgid's own folders (the assistant's program and data: never the project). The "
    "open project is {root} (relative paths start there); the files meant for the user go to {outputs} (outputs/ of "
    "the working folder). Do not retry this path or edit copies of the project found elsewhere.")
OPEN_OWN_FOLDER_REFUSAL = (
    "open_project refused: {path} is inside CarlEgid's own folders (the assistant's program and data), not the user's "
    "project. {current}The files meant for the user go to {outputs} (outputs/ of the working folder). Do not retry: "
    "tell the user where the files are and ask where they want them, if it is unclear.")


def write_scope(agent: Any) -> str:
    """The configured scope: "ask" only when asked for explicitly, everything else is "project"."""
    value = str(getattr(agent, "write_scope", SCOPE_PROJECT) or SCOPE_PROJECT).strip().lower()
    return SCOPE_ASK if value == SCOPE_ASK else SCOPE_PROJECT


def carlegid_roots(services: SettingsView) -> list[Path]:
    """CarlEgid's own repository and data folder (real paths)."""
    roots = [Path(os.path.realpath(REPO_ROOT))]
    paths = getattr(getattr(services, "settings", None), "paths", None)
    data_dir = getattr(paths, "data_dir", None)
    if data_dir:
        roots.append(Path(os.path.realpath(data_dir)))
    return roots + person_folders(services)


def person_folders(services: SettingsView) -> list[Path]:
    """A synthetic person's own folder configured outside the data folder (friend.data_dir), real path."""
    folder = getattr(getattr(getattr(services, "settings", None), "friend", None), "data_dir", "")
    return [Path(os.path.realpath(os.path.expanduser(folder)))] if str(folder or "").strip() else []


def _under_any(path: Path, roots: list[Path]) -> bool:
    return any(path == root or path.is_relative_to(root) for root in roots)


def _data_dir(services: SettingsView) -> Path | None:
    data_dir = getattr(getattr(getattr(services, "settings", None), "paths", None), "data_dir", None)
    return Path(os.path.realpath(data_dir)) if data_dir else None


def _working_folders(context: "ToolContext", data_dir: Path) -> list[Path]:
    """
    What stays writable inside CarlEgid's data folder: the chat's working and scratch folders, and a project (or
    /add-dir folder) that lives INSIDE the data folder (the chat's own worktree, data/chat_worktrees/...). A project
    that CONTAINS the data folder (CarlEgid's repository) does not make the data folder writable.
    """
    from engine.coding.workspace.scratch import scratch_dir

    real = lambda p: Path(os.path.realpath(p))                     # noqa: E731
    folders = [real(context.workspace), real(scratch_dir(context))]
    roots = [context.project_root, *(getattr(context, "extra_roots", None) or ())]
    folders += [real(r) for r in roots if r and real(r) != data_dir and real(r).is_relative_to(data_dir)]
    return folders


def open_project_refusal(folder: Path, context: "ToolContext") -> str | None:
    """
    The refusal for open_project on CarlEgid's own folders (None = the call goes on to its dialog): the data folder
    is never a project; the repository is refused when another project is already open (the model moving out of the
    user's project), and left to the confirmation dialog when none is.
    """
    folder = Path(os.path.realpath(folder))
    current = getattr(context, "project_root", None)
    current = Path(os.path.realpath(current)) if current else None
    if current is not None and folder == current:
        return None                                      # re-opening the project already open changes nothing
    data_dir = _data_dir(context.services)
    in_data = data_dir is not None and _under_any(folder, [data_dir])
    in_repo = _under_any(folder, [Path(os.path.realpath(REPO_ROOT))])
    if not in_data and not (in_repo and current is not None):
        return None
    note = (f"The open project is {current} (the one the user chose: keep working there). " if current is not None
            else "")
    return OPEN_OWN_FOLDER_REFUSAL.format(path=folder, current=note, outputs=context.workspace / "outputs")


def applies(coding: bool, context: "ToolContext") -> bool:
    """The check concerns coding turns with an open project only."""
    return bool(coding) and getattr(context, "project_root", None) is not None


def written_paths(tool: "Tool", arguments: dict, context: "ToolContext", impact: Any) -> list[Path]:
    """Every path the call would write or delete: the impact of a command / script, else a write tool's targets."""
    if impact is not None:
        return [*getattr(impact, "writes", []), *getattr(impact, "deletes", [])]
    if getattr(tool, "path_scope", None) != PATH_SCOPE_WRITE:
        return []
    from engine.tools.framework.call_paths import call_target_paths

    return [Path(os.path.realpath(p)) for p in call_target_paths(tool, arguments, context)]


def refusal_for(tool: "Tool", arguments: dict, context: "ToolContext", impact: Any = None) -> str | None:
    """The refusal text for a call that writes where a coding turn must not ("" / None = the call may go on)."""
    from engine.security.permissions.impact import zone_for

    paths = written_paths(tool, arguments, context, impact)
    if not paths:
        return None
    root = str(context.project_root)
    outputs = str(context.workspace / "outputs")
    data_dir = _data_dir(context.services)
    if data_dir is not None:                             # the data folder even when CarlEgid's repository is the project
        working = _working_folders(context, data_dir)
        for path in paths:
            real = Path(os.path.realpath(path))
            if _under_any(real, [data_dir]) and not _under_any(real, working):
                return OWN_FOLDER_REFUSAL.format(path=path, root=root, outputs=outputs)
    persons_elsewhere = person_folders(context.services)       # another person's memory: never, even in `ask` mode
    for path in paths:
        if _under_any(Path(os.path.realpath(path)), persons_elsewhere):
            return OWN_FOLDER_REFUSAL.format(path=path, root=root, outputs=outputs)
    zone = zone_for(context)
    outside = [p for p in paths if not zone.writable(p)]
    if not outside:
        return None
    own = carlegid_roots(context.services)
    for path in outside:
        if _under_any(path, own):
            return OWN_FOLDER_REFUSAL.format(path=path, root=root, outputs=outputs)
    services: SettingsView = context.services
    if write_scope(getattr(services.settings, "agent", None)) == SCOPE_ASK:
        return None                                      # today's dialog decides
    return REFUSAL.format(path=outside[0], root=root, outputs=outputs)


async def check_write_scope(tool: "Tool", arguments: dict, context: "ToolContext", impact: Any = None,
                            coding: bool = True) -> str | None:
    """
    The permission step's entry: None when the call may go on to the dialog, else the refusal. `impact` is the one
    the path rules step already computed (a shell / Python call); when it is missing for an impact-aware tool it is
    computed here, in a thread.
    """
    if not applies(coding, context):
        return None
    try:
        if impact is None:
            from engine.security.permissions.impact import IMPACT_TOOLS, impact_for_call
            if tool.name in IMPACT_TOOLS or callable(getattr(tool, "call_impact", None)):
                impact = await asyncio.to_thread(impact_for_call, tool.name, arguments, context)
        return refusal_for(tool, arguments, context, impact)
    except Exception as exc:                             # a judgement that fails leaves the call to the dialog
        logger.warning("Write scope of %s not judged: %s", tool.name, exc)
        return None
