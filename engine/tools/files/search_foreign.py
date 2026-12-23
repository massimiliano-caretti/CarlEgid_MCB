"""
The text search's answer without the files of a foreign folder (engine/core/foreign_dirs.py: a nested folder with an
extension's manifest or a repository of its own). ripgrep has no marker rule, so it runs with --null (every printed
path followed by a NUL, which makes the path exact whatever its characters) and its lines are rebuilt here in the
ordinary form, the ones inside a foreign folder left out. The fallback search (search_fallback.py) never enters one.

    ripgrep_lines(output, mode, root)   ripgrep's --null output -> its ordinary lines, foreign files left out
"""

from __future__ import annotations

import re
from pathlib import Path

from engine.core import foreign_dirs

_NUMBER = re.compile(r"^\d+([:-])")          # after the path: "12:text" (a match) or "12-text" (a context line)


def ripgrep_lines(output: str, mode: str, root: Path) -> list[str]:
    """The lines ripgrep prints without --null ("path:12:text", "path-12-text", "path:3", "path", "--")."""
    base = root if root.is_dir() else root.parent
    inside = foreign_dirs.checker(base)

    def kept(path: str) -> bool:
        try:
            parts = Path(path).relative_to(base).parts
        except ValueError:
            return True
        return not inside(parts)

    if mode == "files":
        return [path for path in output.replace("\n", "\0").split("\0") if path and kept(path)]
    lines: list[str] = []
    for line in output.splitlines():
        if "\0" not in line:                       # a block separator "--", or a single file's line (no path)
            if not (line == "--" and (not lines or lines[-1] == "--")):
                lines.append(line)
            continue
        path, rest = line.split("\0", 1)
        if kept(path):
            number = _NUMBER.match(rest)
            lines.append(f"{path}{number.group(1) if number and mode != 'count' else ':'}{rest}")
    while lines and lines[-1] == "--":
        lines.pop()
    return lines
