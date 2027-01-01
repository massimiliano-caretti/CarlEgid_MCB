"""
Where workflow files live, the "/" menu entries they give, and the owner's consent for a foreign project's files.

    <project>/.carlegid/workflows/<name>.yaml   the open project's workflows (first: a name found here wins)
    ~/.carlegid/workflows/<name>.yaml           the owner's own workflows (every chat)

A file is listed as "/workflow:<name>" (its stem; .yml too). A file that does not validate is listed among the errors
with its problems, never run. Nothing here runs anything.

Consent (reuses engine/coding/workspace/project_trust.py): a workflow of a project that looks cloned or downloaded
(foreign_reason) runs sub-agents on instructions someone else wrote, so the first start asks the owner ONCE per
project (a permission dialog, always asked); the answer is remembered in <data_dir>/workflow_trust.json, separately
from the project-local programs' answer. The owner's own folder and the user's own projects never ask. Network users
never get workflows.
"""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from typing import Any, Callable

from engine.agents.workflows.definition import NAME, Workflow, WorkflowError, parse_workflow
from engine.core.i18n import msg
from engine.core.service_views import SettingsView

logger = logging.getLogger(__name__)

FOLDER = ".carlegid/workflows"
SOURCE_PROJECT, SOURCE_USER = "project", "user"
SUFFIXES = (".yaml", ".yml")
MAX_FILES = 100
PREFIX = "workflow:"
TRUST_STORE = "workflow_trust.json"
PERMISSION_TOOL = "project_workflows"


def enabled(settings: Any) -> bool:
    return getattr(getattr(settings, "agent", None), "workflows", True) is not False


def _home(home: Callable[[], Path] | None) -> Path | None:
    try:
        return Path((home or Path.home)())
    except RuntimeError:                       # no home folder (service account)
        return None


def _roots(project_root: Path | None, home: Callable[[], Path] | None) -> list[tuple[Path, str]]:
    roots = [(Path(project_root), SOURCE_PROJECT)] if project_root is not None else []
    home_folder = _home(home)
    if home_folder is not None and (project_root is None or Path(project_root).resolve() != home_folder.resolve()):
        roots.append((home_folder, SOURCE_USER))
    return roots


def _files(folder: Path) -> list[Path]:
    try:
        entries = sorted(folder.iterdir())
    except OSError:
        return []
    return [entry for entry in entries if entry.suffix.lower() in SUFFIXES and entry.is_file()
            and not entry.is_symlink() and not entry.name.startswith(".")][:MAX_FILES]


# --------------------------------------------------------------------------- #
# Discovery
# --------------------------------------------------------------------------- #

def discover(project_root: Path | None, home: Callable[[], Path] | None = None) -> tuple[list[Workflow], list[dict]]:
    """(the usable workflows, project first; the unusable files with their problems)."""
    found: dict[str, Workflow] = {}
    errors: list[dict] = []
    for root, source in _roots(project_root, home):
        for path in _files(root / FOLDER):
            name = path.stem.lower()
            if not NAME.fullmatch(name):
                errors.append({"path": str(path), "problems": ["not a usable name (letters, digits, - and _)"]})
                continue
            if name in found:
                continue
            try:
                found[name] = parse_workflow(path.read_text(encoding="utf-8", errors="replace"), name,
                                             path=str(path), source=source)
            except WorkflowError as exc:
                errors.append({"path": str(path), "problems": exc.problems})
            except OSError as exc:
                errors.append({"path": str(path), "problems": [str(exc)]})
    return list(found.values()), errors


def find(name: str, project_root: Path | None, home: Callable[[], Path] | None = None) -> Workflow:
    """The workflow of that name; WorkflowError (its problems, or the names available) otherwise."""
    name = str(name or "").strip().lower().removeprefix(PREFIX)
    workflows, errors = discover(project_root, home)
    for workflow in workflows:
        if workflow.name == name:
            return workflow
    for error in errors:
        if Path(error["path"]).stem.lower() == name:
            raise WorkflowError([f"{error['path']}: {problem}" for problem in error["problems"]])
    available = ", ".join(workflow.name for workflow in workflows) or "none"
    raise WorkflowError([f"no workflow {name} (available: {available}; files in {FOLDER}/ of the project or of "
                         "the home folder)"])


# --------------------------------------------------------------------------- #
# Consent for a foreign project's workflows
# --------------------------------------------------------------------------- #

def _store(settings: Any):
    from engine.coding.workspace.project_trust import TrustStore, _real

    data_dir = Path(getattr(getattr(settings, "paths", None), "data_dir", None) or Path.home() / ".carlegid")
    return TrustStore(_real(data_dir) / TRUST_STORE)


def _foreign(workflow: Workflow, root: Path | None, settings: Any) -> str:
    """Why this workflow needs the owner's consent ("" = it does not)."""
    from engine.coding.workspace import project_trust

    if workflow.source != SOURCE_PROJECT or root is None or project_trust.mode_of(settings) == project_trust.MODE_TRUST:
        return ""
    return project_trust.foreign_reason(root)


def trusted(workflow: Workflow, root: Path | None, settings: Any) -> bool:
    """May this workflow run without asking (never asks)?"""
    return not _foreign(workflow, root, settings) or _store(settings).get(root) is True


async def ensure_trusted(context: Any, workflow: Workflow) -> bool:
    """trusted(), asking the owner ONCE per foreign project (remembered); never asks without a person to ask."""
    root = getattr(context, "project_root", None)
    settings = getattr(context.services, "settings", None)
    reason = await asyncio.to_thread(_foreign, workflow, root, settings)
    if not reason:
        return True
    store = _store(settings)
    remembered = store.get(root)
    if remembered is not None:
        return remembered
    permissions = getattr(context.services, "permissions", None)
    if (permissions is None or not hasattr(permissions, "request") or getattr(context, "restricted", False)
            or not getattr(context, "interactive", True)):
        return False
    summary = msg("Run the workflow {name} found inside the project {root}? The project looks cloned or downloaded "
                  "({reason}): its workflow files are someone else's instructions for your agents. The answer is "
                  "remembered for this project.", name=workflow.name, root=str(root), reason=reason)
    report: dict = {}
    allowed = await permissions.request(context.conversation_id, PERMISSION_TOOL,
                                        {"root": str(root), "workflow": workflow.path}, summary, context.emit,
                                        force_ask=True, always_ask=True, report=report)
    if not report.get("answered", True):
        return False                            # expired or stopped: asked again next time
    store.set(root, bool(allowed), reason)
    return bool(allowed)


# --------------------------------------------------------------------------- #
# The "/" menu
# --------------------------------------------------------------------------- #

def menu_entries(services: SettingsView, project_root: Path | None) -> list[dict]:
    """The "/workflow:<name>" entries of the chat's "/" menu (none with agent.workflows off)."""
    if not enabled(getattr(services, "settings", None)):
        return []
    try:
        workflows, _ = discover(project_root)
    except Exception as exc:                  # a help: never breaks the menu
        logger.warning("Workflows not read: %s", exc)
        return []
    return [{"name": PREFIX + workflow.name, "kind": "workflow", "source": workflow.source,
             "description": workflow.description or f"workflow of {len(workflow.steps)} steps",
             "argument_hint": " ".join(f"{item.name}=..." for item in workflow.inputs), "path": workflow.path}
            for workflow in workflows]


def parse_arguments(text: str) -> tuple[dict[str, str], str]:
    """'area=engine depth=2' -> ({area: engine, depth: 2}, ""); 'resume [run]' -> ({}, run or "last")."""
    import shlex

    try:
        words = shlex.split(text or "")
    except ValueError:
        words = (text or "").split()
    if words and words[0].lower() == "resume":
        return {}, words[1] if len(words) > 1 else "last"
    values: dict[str, str] = {}
    loose: list[str] = []
    for word in words:
        key, sep, value = word.partition("=")
        if sep and NAME.fullmatch(key.lower()):
            values[key.lower()] = value
        else:
            loose.append(word)
    if loose:
        values.setdefault("_text", " ".join(loose))
    return values, ""
