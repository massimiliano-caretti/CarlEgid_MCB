"""
The project's files that mention a name, opened on the language server before a project-wide request.

A server that has just started may not have read the whole workspace yet: right after its start basedpyright gave the
uses of `area` without the one inside pkg/geometry.py, and gave it 3 s later (F106b, G:001.0164). A file open on the
server is always searched, so before references / rename the files of the same language that mention the name as a
whole word are opened first: the answer (and a rename's edits) no longer depend on how far the server's own scan got.

  name_at(lines, line, column)                  the identifier at a 1-based position ("" = none)
  files_mentioning(root, path, name)            those files, the asked one left out (bounded: MAX_FILES, MAX_BYTES)
  open_mentions(client, path, line, column)     opens them on the client's server; how many were opened now
  registered(methods, method, params)           the methods a server registers dynamically (pull diagnostics:
                                                basedpyright offers it only this way, its first published set is empty)
"""

from __future__ import annotations

import contextlib
import re
from pathlib import Path

from engine.coding.lsp.protocol import LspError
from engine.core import foreign_dirs

MAX_FILES = 300                            # opened at most per request (a huge project: the server's own scan)
MAX_BYTES = 1_000_000                      # a larger file is generated or data: not opened
SKIPPED_DIRS = {"node_modules", "__pycache__", "venv", "env", "site-packages", "dist", "build", "target"}
FAMILIES = ((".py", ".pyi"), (".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".mts", ".cts"),
            (".c", ".h", ".cc", ".cpp", ".cxx", ".hpp", ".hh"))
IDENTIFIER = re.compile(r"[A-Za-z_$][\w$]*")


def name_at(lines: list[str], line: int, column: int) -> str:
    if not 1 <= line <= len(lines):
        return ""
    for match in IDENTIFIER.finditer(lines[line - 1]):
        if match.start() <= column - 1 <= match.end():
            return match.group()
    return ""


def _suffixes(path: Path) -> tuple[str, ...]:
    suffix = path.suffix.lower()
    return next((family for family in FAMILIES if suffix in family), (suffix,) if suffix else ())


def files_mentioning(root: Path, path: Path, name: str) -> list[Path]:
    suffixes = _suffixes(path)
    if not name or not suffixes or not root.is_dir():
        return []
    word = re.compile(rf"(?<![\w$]){re.escape(name)}(?![\w$])")
    asked = path.resolve()
    found: list[Path] = []
    for folder, dirs, files in foreign_dirs.walk(root):
        dirs[:] = sorted(d for d in dirs if d not in SKIPPED_DIRS and not d.startswith("."))
        for file_name in sorted(files):
            candidate = Path(folder, file_name)
            if not file_name.lower().endswith(suffixes) or candidate.resolve() == asked:
                continue
            try:
                if candidate.stat().st_size > MAX_BYTES or not word.search(candidate.read_text("utf-8", "replace")):
                    continue
            except OSError:
                continue
            found.append(candidate)
            if len(found) >= MAX_FILES:
                return found
    return found


async def open_mentions(client, path: Path | str, line: int, column: int) -> int:
    path = Path(path).resolve()
    name = name_at(await client.sync_file(path), line, column)
    opened = 0
    for other in files_mentioning(client.root, path, name):
        opened += client.document_version(other.resolve()) is None
        with contextlib.suppress(LspError):
            await client.sync_file(other)
    return opened


def registered(methods: set[str], method: str, params) -> None:
    key = "registrations" if method == "client/registerCapability" else "unregisterations"
    names = {str(item.get("method")) for item in (params or {}).get(key) or []}
    if key == "registrations":
        methods |= names
    else:
        methods -= names


__all__ = ["MAX_FILES", "name_at", "files_mentioning", "open_mentions", "registered"]
