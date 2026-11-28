"""
Paths for the coding tools.

  resolve_code_path   absolute path: "~" and "/" stay as they are, relative ones start
                      from the open project (or from the working folder of the chat)
  is_freely_writable  where the agent can edit files without asking: working folder
                      of the chat, project opened by the user and the folders added with /add-dir
  working_roots       the open project + the added folders (every permission check treats them alike)
  new_path_problem    why a path written by the model would create a wrong folder (live 2026-10-23, chat 00000000 in
                      VS Code: "data/workspace/<chat id> /video_face_tagger.py" made, inside the owner's project, a
                      copy of CarlEgid's working-folder path whose last folder ends with a space)
  IGNORED_DIRS        folders to skip in searches (dependencies, caches, builds)
"""

from __future__ import annotations

import os
from pathlib import Path

from engine.tools.framework.base import ToolContext

IGNORED_DIRS = {
    ".git", ".hg", ".svn", "node_modules", "__pycache__", ".venv", "venv", "env", ".mypy_cache", ".pytest_cache",
    ".ruff_cache", ".tox", "dist", "build", ".next", ".cache", "target", ".idea", ".vscode", "site-packages",
}


def resolve_code_path(raw: str, context: ToolContext) -> Path:
    """The path a tool works on ("home/<user>/..." with its lost leading "/" given back: project_alias.absolute)."""
    from engine.coding.workspace import project_alias

    text = project_alias.absolute((raw or "").strip(), context)
    root = getattr(context, "code_root", None)        # a context with no project (a domain tool): paths as they are
    if text.startswith(("/", "~")):
        absolute = Path(os.path.expanduser(text))
        inside = guessed_project_path(absolute, root) if root is not None else None
        return (root / inside).resolve() if inside is not None else absolute.resolve()
    return (root / without_project_name(text, root)).resolve() if root is not None else Path(text).resolve()


def _parts(text: str) -> list[str]:
    return [part for part in text.replace("\\", "/").split("/") if part and part != "."]


def without_project_name(text: str, root: Path) -> str:
    """
    A relative path that repeats the end of the project's own path is a path of the project (live 2026-11-06, project
    FACE_TAG: "FACE_TAG/core/engine.py" built FACE_TAG/FACE_TAG/..., "CARLEGID_CODING/FACE_TAG/core/engine.py" was
    looked for in FACE_TAG/CARLEGID_CODING/..., and "home/<user>/.../FACE_TAG/x" is the absolute path without its "/").
    Never when the project has a folder of that first name; with the project's name alone the rest must start with
    something the project already has, so a new package named like the project ("myapp/__init__.py" in myapp) is
    still created where asked.
    """
    parts = _parts(text)
    if not parts or (root / parts[0]).exists():
        return text
    tail = [part for part in root.parts if part != root.anchor]
    repeated = next((k for k in range(min(len(parts), len(tail)), 0, -1) if parts[:k] == tail[-k:]), 0)
    if not repeated:
        return text
    rest = parts[repeated:]
    if not rest:
        return "."                                      # the project itself
    if repeated == 1 and not (root / rest[0]).exists():
        return text
    return "/".join(rest)


def guessed_project_path(absolute: Path, root: Path) -> str | None:
    """
    An absolute path that does not exist, whose folders up to a folder named like the project do not exist either, is
    the project's path guessed wrong (live 2026-11-06: "~/Scrivania/PYTHON CODE/CARLEGID_CODING/FACE_TAG/core/x.py"
    for ~/PYTHON CODE/CARLEGID_CODING/FACE_TAG): the part after the name, relative to the project. None otherwise
    (an existing path, or a real folder of the same name elsewhere, /tmp/FACE_TAG, stays what it is).
    """
    try:
        if absolute.exists() or absolute.is_relative_to(root):
            return None
    except (OSError, ValueError):
        return None
    parts = absolute.parts
    for index in range(len(parts) - 1, 0, -1):
        if parts[index] == root.name and not Path(*parts[:index]).exists():
            rest = parts[index + 1:]
            return "/".join(rest) if rest else "."
    return None


def working_roots(context: ToolContext) -> list[Path]:
    """The user's folders of the chat: the open project and the folders added with /add-dir (same rules for all)."""
    roots = [context.project_root] if context.project_root else []
    return roots + list(getattr(context, "extra_roots", None) or ())


def is_freely_writable(path: Path, context: ToolContext) -> bool:
    roots = [context.workspace] + working_roots(context)
    return any(path.resolve().is_relative_to(root.resolve()) for root in roots)


def display_path(path: Path, context: ToolContext) -> str:
    """Short path to show to the model (relative to the project when possible)."""
    try:
        return str(path.relative_to(context.code_root))
    except ValueError:
        return str(path)


def _project_target(parts: list[str], conversation: str, project: Path) -> Path:
    """Where a path copied from data/workspace/<chat>/[<project name>/]... belongs in the open project."""
    after = [part for part in parts[parts.index(conversation) + 1:] if part]
    if after and after[0] == project.name:
        after = after[1:]
    return project.joinpath(*after) if after else project


def new_path_problem(raw: str, context: ToolContext) -> str:
    """Empty when the path is fine; else the reason to give the model (nothing is created)."""
    parts = (raw or "").strip().replace("\\", "/").split("/")
    spaced = next((part for part in parts if part and part != part.strip()), None)
    if spaced is not None:
        return (f"the name {spaced!r} in the path begins or ends with a space: write the path again without it "
                f"({'/'.join(part.strip() for part in parts)!r})")
    project = getattr(context, "project_root", None)
    conversation = str(getattr(context, "conversation_id", "") or "")
    from engine.coding.workspace import project_alias

    if project_alias.absolute(raw, context) != raw:
        return ""                                         # "home/<user>/...": resolve_code_path makes it absolute
    if (project and not raw.strip().startswith(("/", "~")) and conversation and conversation in parts
            and context.code_root.resolve() != context.workspace.resolve()):
        return (f"{raw.strip()!r} copies CarlEgid's own working folder of this chat into the open project "
                f"({context.code_root}): write the file in the project, i.e. "
                f"{str(_project_target(parts, conversation, Path(context.code_root)))!r} "
                f"(CarlEgid's own folder is only for scratch work)")
    return ""

