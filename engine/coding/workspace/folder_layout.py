"""
Folders of the same name in two places of a project, one of them empty (after a mkdir of run_shell); a tests/ tree
mirroring the code's folders is not a duplicate.

Live 2026-11-06 (FACE_TAG): `mkdir -p FACE_TAG/{src,tests,mcp,schemas,outputs}` then
`mkdir -p FACE_TAG/src/{core,web,mcp,schemas}`: the code went into src/mcp and src/schemas, and mcp/ and schemas/ at the
top stayed empty, against the owner's rule "every script in its pertinent folder". The model is told at once.

    duplicate_note(root)   one line naming the pairs ("" = none); a bounded walk of the first levels, skipping hidden,
                           virtual-environment and dependency folders
"""

from __future__ import annotations

import re
from pathlib import Path

from engine.core import foreign_dirs

MAX_DEPTH = 3
MAX_DIRS = 400
SKIP = {"node_modules", "__pycache__", "venv", ".venv", "env", "dist", "build", "site-packages", "logs", "scratch"}
TEST_PARTS = {"tests", "test", "spec", "specs", "__tests__"}
MKDIR = re.compile(r"(?:^|[\s;&|(])mkdir\b")


def creates_folders(command: str) -> bool:
    return bool(MKDIR.search(command or ""))


def _empty(path: Path) -> bool:
    try:
        return not any(path.iterdir())
    except OSError:
        return False


def duplicate_note(root: Path) -> str:
    """The note about same-named folders where one is empty ("" = none)."""
    root = Path(root)
    by_name: dict[str, list[Path]] = {}
    seen = 0
    for current, dirs, _files in foreign_dirs.walk(root):
        depth = len(Path(current).relative_to(root).parts)
        dirs[:] = [d for d in dirs if not d.startswith(".") and d not in SKIP and not d.endswith(".egg-info")]
        if depth >= MAX_DEPTH:
            dirs[:] = []
        for name in dirs:
            by_name.setdefault(name, []).append(Path(current) / name)
            seen += 1
        if seen > MAX_DIRS:
            break
    pairs = []
    for name, paths in sorted(by_name.items()):
        if len(paths) < 2:
            continue
        # tests/ mirroring src/ (tests/core next to src/core) is the usual layout, not a duplicate
        paths = [p for p in paths if not TEST_PARTS & set(p.relative_to(root).parts)]
        if len(paths) < 2:
            continue
        empty = [p for p in paths if _empty(p)]
        if empty:
            shown = ", ".join(f"{p.relative_to(root).as_posix()}/" + (" (empty)" if p in empty else "") for p in paths)
            pairs.append(shown)
    if not pairs:
        return ""
    return ("Next step: folders of the same name in two places (an empty one among them): " + "; ".join(pairs[:4])
            + ". Keep one place per module (remove the empty one) so no file ends up in the wrong folder.")


__all__ = ["creates_folders", "duplicate_note"]
