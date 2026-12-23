"""
Foreign folders inside a tree: a nested folder that belongs to another program and is never read, indexed, searched,
linted, tested, backed up or exported as part of the tree it sits in (the container add-on's installed instance in
CarlEgid's folder, a nested clone, a submodule, a git worktree).

A folder is foreign when it is NOT the walk's own root and holds one of MARKERS:

    extension.json   an extension's manifest (a separate program placed in the folder, reached only through its own
                     connector, e.g. settings extensions.container)
    .git             a repository of its own (a folder, or a file: a submodule, a worktree)

No folder name is ever listed: the rule is the marker, so any extension under any name is left alone the same way.
The walk's root itself is never foreign to its own walk (CarlEgid's own .git, a project opened on its own).

    foreign(folder)                   the folder holds a marker
    prune(current, subdirs)           os.walk's subdirs without the foreign ones (assign back: subdirs[:] = ...)
    walk(root, **options)             os.walk(root) that never enters a foreign folder
    checker(root)                     a cached test of a relative path's parts (for walks of rglob / glob)
    outside_foreign(root, relatives)  the relative paths that no foreign folder below root holds (each folder looked
                                      at once): for lists that come from `git ls-files`, rglob or another tool
    inside_foreign(root, path)        the one-path form of outside_foreign

Stdlib only and nothing at import time: any layer (and tests/test_structure.py) may use it.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Callable, Iterable, Iterator, Sequence

MARKERS = ("extension.json", ".git")


def foreign(folder: str | os.PathLike) -> bool:
    """True when the folder holds an extension's manifest or a repository of its own (a link counts as present)."""
    return any(os.path.lexists(os.path.join(folder, marker)) for marker in MARKERS)


def prune(current: str | os.PathLike, subdirs: Iterable[str]) -> list[str]:
    """The sub-folders of `current` that are not foreign (os.walk never goes into the others)."""
    return [name for name in subdirs if not foreign(os.path.join(current, name))]


def walk(root: str | os.PathLike, **options) -> Iterator[tuple[str, list[str], list[str]]]:
    """os.walk(root, **options) without the foreign folders below root; the caller may still prune subdirs itself."""
    for current, subdirs, files in os.walk(root, **options):
        subdirs[:] = prune(current, subdirs)
        yield current, subdirs, files


def checker(root: str | os.PathLike) -> Callable[[Sequence[str]], bool]:
    """A test with its own cache: the parts of a path relative to `root` (the entry last) lie inside a foreign folder
    below root. Each folder is looked at once, however many paths share it."""
    base = Path(root)
    seen: dict[str, bool] = {}

    def inside(parts: Sequence[str]) -> bool:
        for depth in range(1, len(parts)):                 # the last part is the entry itself, never its own folder
            key = "/".join(parts[:depth])
            if key not in seen:
                seen[key] = foreign(base / key)
            if seen[key]:
                return True
        return False

    return inside


def outside_foreign(root: str | os.PathLike, relatives: Iterable[str | os.PathLike]) -> list:
    """The paths (relative to `root`, "/" or os.sep separated) that no foreign folder below `root` holds, in order; a
    folder entry written with its "/" (git ls-files --others --directory, an untracked nested clone) that is itself
    foreign is left out too."""
    inside, base = checker(root), Path(root)

    def kept(path) -> bool:
        text = str(path).replace(os.sep, "/")
        if text.endswith("/") and foreign(base / text):          # git's "folder/" entry of an untracked repository
            return False
        return not inside([part for part in text.strip("/").split("/") if part])

    return [path for path in relatives if kept(path)]


def inside_foreign(root: str | os.PathLike, path: str | os.PathLike) -> bool:
    """True when `path` (absolute below root, or relative to it) lies inside a foreign folder below root."""
    path = Path(path)
    try:
        relative = path.relative_to(root) if path.is_absolute() else path
    except ValueError:
        return False
    return not outside_foreign(root, [relative.as_posix()])


__all__ = ["MARKERS", "checker", "foreign", "inside_foreign", "outside_foreign", "prune", "walk"]
