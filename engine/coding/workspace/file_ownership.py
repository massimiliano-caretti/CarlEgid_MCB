"""
File ownership of the workers of one change: who may edit which files, and who stepped outside (deterministic).

Shared by the coding team (engine/agents/specialists/team_mode.py, its implementers) and the patch integrator
(engine/coding/workspace/patch_integration.py, the patches of a project's workers): the same rules in one place.

  owns(patterns, path)        a path is inside a set of paths, folders ("src/api/", "src/api/**") or globs ("src/*.py")
  overlap(first, second)      the declared paths two sets share (a path, folder or glob of one inside the other)
  declared_overlaps(parts)    two declared sets that overlap ("a / b: src/x.py"): refused before anything runs
  ownership_conflicts(...)    after the work: (files changed outside their owner's set, files changed by two owners)

A part is anything with `name` and `files` (team_mode.TeamPart, patch_integration.WorkerPatch). No model is asked.
"""

from __future__ import annotations

import fnmatch
from typing import Iterable, Protocol


class Owner(Protocol):
    name: str
    files: list[str]


def normal(path: str) -> str:
    """A relative path with "/" separators and no leading "./"."""
    path = str(path or "").strip().replace("\\", "/")
    while path.startswith("./"):
        path = path[2:]
    return path


def owns(patterns: Iterable[str], path: str) -> bool:
    """True when `path` is one of the paths, inside one of the folders or matched by one of the globs."""
    path = normal(path)
    for pattern in patterns:
        pattern = normal(pattern)
        if not pattern:
            continue
        if pattern.endswith("/**"):
            pattern = pattern[:-2]
        if pattern.endswith("/"):
            if path.startswith(pattern):
                return True
        elif any(char in pattern for char in "*?["):
            if fnmatch.fnmatchcase(path, pattern):
                return True
        elif path == pattern or path.startswith(pattern.rstrip("/") + "/"):
            return True
    return False


def overlap(first: Iterable[str], second: Iterable[str]) -> list[str]:
    """The declared paths two sets share, sorted ([] = the two sets cannot touch the same file)."""
    first, second = list(first), list(second)
    return sorted({normal(p) for p in first if owns(second, normal(p).rstrip("*/") or p)}
                  | {normal(p) for p in second if owns(first, normal(p).rstrip("*/") or p)})


def declared_overlaps(parts: list[Owner]) -> list[str]:
    """Owned sets that overlap ("a / b: src/x.py"): two workers could edit the same files."""
    problems = []
    for index, first in enumerate(parts):
        for second in parts[index + 1:]:
            shared = overlap(first.files, second.files)
            if shared:
                problems.append(f"{first.name} / {second.name}: {', '.join(shared[:4])}")
    return problems


def ownership_conflicts(changes_by_part: dict[str, list[str]], parts: list[Owner]) -> tuple[list[str], list[str]]:
    """(files changed outside their owner's set as "part: path", files changed by more than one part)."""
    by_name = {part.name: part for part in parts}
    outside = [f"{name}: {path}" for name, paths in changes_by_part.items() for path in paths
               if name in by_name and not owns(by_name[name].files, path)]
    seen: dict[str, str] = {}
    overlapping: list[str] = []
    for name, paths in changes_by_part.items():
        for path in paths:
            if path in seen and seen[path] != name:
                overlapping.append(f"{path} ({seen[path]}, {name})")
            seen.setdefault(path, name)
    return outside, overlapping
