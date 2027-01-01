"""
The project's source files once per check, and a glob that means the same thing everywhere.

The list is the repository index's (engine/coding/repo_index/walker.py: `git ls-files` in a work tree, a bounded walk
elsewhere; vendored and generated files left out, .gitignore respected). A glob matches a posix path relative to the
project: "*" never crosses a "/", "**" crosses any number of folders, a pattern without "/" matches the file name.
"""

from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path

from engine.coding.repo_index.walker import list_source_files

MAX_FILES = 20000
TEST_FILE = re.compile(r"(^|/)(tests?/|test_[^/]*\.py$|[^/]*_test\.py$|[^/]*\.(test|spec)\.[jt]sx?$)")


def source_files(project: Path | str, limit: int = MAX_FILES) -> list[str]:
    files, _ = list_source_files(Path(project), limit)
    return files


def is_test(path: str) -> bool:
    return bool(TEST_FILE.search(path))


@lru_cache(maxsize=256)
def _pattern(glob: str) -> re.Pattern:
    out, i = [], 0
    while i < len(glob):
        if glob.startswith("**/", i):
            out.append("(?:.*/)?")
            i += 3
        elif glob.startswith("**", i):
            out.append(".*")
            i += 2
        elif glob[i] == "*":
            out.append("[^/]*")
            i += 1
        elif glob[i] == "?":
            out.append("[^/]")
            i += 1
        else:
            out.append(re.escape(glob[i]))
            i += 1
    return re.compile("".join(out) + r"\Z")


def matches(path: str, glob: str) -> bool:
    if not glob:
        return True
    target = path if "/" in glob else path.rsplit("/", 1)[-1]
    return bool(_pattern(glob).match(target))


__all__ = ["MAX_FILES", "is_test", "matches", "source_files"]
