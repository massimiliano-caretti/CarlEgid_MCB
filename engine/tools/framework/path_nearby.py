"""
The existing path nearest to one that does not exist, by its names (path_repair.py uses it for the read tools' repair
and for the hints of every file tool).

Live 2026-11-06 (chat 00000000): VS Code had opened the project through the Desktop link "Scrivania/ PYTHON CODE"
(its name begins with a space); the model wrote "/home/user/Scrivania/PYTHON CODE/CARLEGID_CODING/FACE_TAG"
three times, and the hint offered "Scrivania" and CarlEgid's own folder of the chat instead of the project.

nearby(path, project) tries, cheapest first, and returns the first that exists (its real path, links resolved):
  1. the open project's name in the path: the project root plus what follows the name
  2. a component that differs from an existing name of its folder only by spaces or case (" PYTHON CODE")
  3. one component too many dropped ("Scrivania/PYTHON CODE" -> "PYTHON CODE" under the same parent)
"""

from __future__ import annotations

import os
from pathlib import Path

MAX_NAMES = 2000


def _names(folder: Path) -> list[str]:
    try:
        with os.scandir(folder) as entries:
            return [entry.name for _, entry in zip(range(MAX_NAMES), entries)]
    except OSError:
        return []


def _same_name(folder: Path, name: str) -> str | None:
    wanted = name.strip().casefold()
    return next((found for found in _names(folder) if found != name and found.strip().casefold() == wanted), None)


def nearby(path: Path, project: Path | None = None) -> Path | None:
    parts = Path(path).parts
    if len(parts) < 2:
        return None
    if project is not None:
        name = Path(project).name
        if name in parts[1:]:
            candidate = Path(project).joinpath(*parts[len(parts) - parts[::-1].index(name):])
            if candidate.exists():
                return Path(os.path.realpath(candidate))
    for index in range(1, len(parts)):
        folder = Path(*parts[:index])
        if not folder.is_dir():
            break
        fixed = _same_name(folder, parts[index])
        if fixed is not None:
            candidate = folder.joinpath(fixed, *parts[index + 1:])
            if candidate.exists():
                return Path(os.path.realpath(candidate))
    for index in range(1, len(parts) - 1):
        candidate = Path(*parts[:index], *parts[index + 1:])
        if candidate.exists():
            return Path(os.path.realpath(candidate))
    return None


__all__ = ["nearby"]
