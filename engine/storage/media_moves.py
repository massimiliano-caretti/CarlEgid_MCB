"""
Records that keep a path of before (a chat's file row, a chosen profile image, a gallery record) keep working after
the media migration (engine/maintenance/media_migration) moved the file into its home's media folder: current(path)
is the path itself while it exists, else where the migration moved it (its moves file, <data>/CARLEGID_SYSTEM/media/
moved.tsv, one "<old path>\t<new path>" per line, written only by the migration), else the path unchanged.
Read old, write new: nothing rewrites the records.
"""

from __future__ import annotations

import os
import threading
from pathlib import Path

FILE = "moved.tsv"
_lock = threading.Lock()
_cache: dict[str, tuple[tuple[int, int], dict[str, str]]] = {}


def file_of(data_dir: Path | str) -> Path:
    from engine.storage import media_home

    home = media_home.system_home(data_dir)                # <data>/CARLEGID_SYSTEM
    return media_home.media_of(home) / FILE


def table(data_dir: Path | str) -> dict[str, str]:
    """old path -> new path (re-read only when the file changed)."""
    record = file_of(data_dir)
    try:
        stat = record.stat()
    except OSError:
        return {}
    key = (stat.st_mtime_ns, stat.st_size)
    with _lock:
        kept = _cache.get(str(record))
        if kept is not None and kept[0] == key:
            return kept[1]
    found: dict[str, str] = {}
    try:
        for line in record.read_text(encoding="utf-8").splitlines():
            old, tab, new = line.partition("\t")
            if tab and os.path.isabs(old) and os.path.isabs(new):
                found[old] = new
    except OSError:
        return {}
    with _lock:
        _cache[str(record)] = (key, found)
    return found


def current(path: str | Path | None) -> str:
    """The file a recorded path names now (module docstring); "" for no path."""
    if not path:
        return ""
    text = str(path)
    if os.path.lexists(text):
        return text
    from engine.storage import media_home

    base = media_home.data_dir()
    moved = table(base).get(text) if base is not None else None
    return moved if moved and os.path.lexists(moved) else text


def record(data_dir: Path | str, moves: list[tuple[str, str]]) -> None:
    """Appends moves (the migration's --write, after each verified move)."""
    target = file_of(data_dir)
    target.parent.mkdir(parents=True, exist_ok=True)
    with _lock, open(target, "a", encoding="utf-8") as handle:
        for old, new in moves:
            handle.write(f"{old}\t{new}\n")


__all__ = ["FILE", "current", "file_of", "record", "table"]
