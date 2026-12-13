"""
The local copy of Pyodide (CPython compiled to WebAssembly) that runs a code artifact's Python in the browser
(docs/ARTIFACTS.md §7 "Run"). It is downloaded ONCE, by the owner's command, never at run time and never from a CDN:

    python scripts/install/fetch_pyodide.py        the pinned release below, checked against its SHA-256, into
                                                   <data_dir>/pyodide/<VERSION>/ (every package wheel checked again
                                                   against the release's own pyodide-lock.json)

The engine only SERVES those files, as static bytes, on the artifacts origin (/a/_pyodide/<file>, run_routes.py): it
never imports, runs or reads them as code. A missing copy is not an error: the Run panel says how to fetch it.

  VERSION, ARCHIVE_URL, ARCHIVE_SHA256, ARCHIVE_BYTES   the pinned release (pyodide/pyodide on GitHub)
  PACKAGES                     the packages kept by default (with what they need): numpy, pandas, matplotlib, micropip
  folder(data_dir)             <data_dir>/pyodide/<VERSION>
  available(data_dir)          the copy is there (its loader, its WebAssembly, its standard library and its lock file)
  path_of(data_dir, name)      the path of one file of the copy, None for anything else (no "..", no folders, no
                               hidden files, no links: only the copy's own regular files)
  FETCH_COMMAND                what the panel tells the owner to run
"""

from __future__ import annotations

import re
from pathlib import Path

VERSION = "314.0.8"
ARCHIVE_NAME = f"pyodide-{VERSION}.tar.bz2"
ARCHIVE_URL = f"https://github.com/pyodide/pyodide/releases/download/{VERSION}/{ARCHIVE_NAME}"
ARCHIVE_SHA256 = "ce4ac9b450c22b1cee278ddda7c12ee5b83acb1f967d0675fff189be6739e574"
ARCHIVE_BYTES = 337_497_951
PACKAGES = ("numpy", "pandas", "matplotlib", "micropip")
FOLDER = "pyodide"
FETCH_COMMAND = "python scripts/install/fetch_pyodide.py"
REQUIRED = ("pyodide.js", "pyodide.mjs", "pyodide.asm.mjs", "pyodide.asm.wasm", "python_stdlib.zip", "pyodide-lock.json")
MAX_FILE_BYTES = 128 * 1024 * 1024
_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+-]{0,200}$")
_TYPES = {".js": "text/javascript", ".mjs": "text/javascript", ".wasm": "application/wasm", ".json": "application/json",
          ".zip": "application/zip", ".whl": "application/zip", ".tar": "application/x-tar", ".txt": "text/plain",
          ".py": "text/plain", ".map": "application/json", ".ts": "text/plain"}


def folder(data_dir: Path | str) -> Path:
    return Path(data_dir) / FOLDER / VERSION


def available(data_dir: Path | str) -> bool:
    place = folder(data_dir)
    return all((place / name).is_file() for name in REQUIRED)


def media_type(name: str) -> str:
    suffix = name[name.rfind("."):].lower() if "." in name else ""
    return _TYPES.get(suffix, "application/octet-stream")


def path_of(data_dir: Path | str, name: str) -> Path | None:
    """One file of the local copy by its bare name; None for any other name (a path, a hidden file, a link out of the
    folder, a file over MAX_FILE_BYTES)."""
    if not _NAME.match(str(name or "")) or ".." in name:
        return None
    place = folder(data_dir)
    target = place / name
    try:
        if target.is_symlink() or not target.is_file() or target.resolve().parent != place.resolve():
            return None
        return target if target.stat().st_size <= MAX_FILE_BYTES else None
    except OSError:
        return None
