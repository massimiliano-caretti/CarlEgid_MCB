"""
The files a chat-space move touches, and their copies: the framework's file, every chat space's file (the persons'
conversations, CarlEgid's per user), each person's person.json (a copy of the data folder must still find its
persons). SQLite files are copied by the backup API from a read-only connection (a running engine's file included:
its write-ahead log is read, nothing is written to it), each copy checked (integrity_check), a manifest of sha256.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import time
import urllib.parse
from contextlib import closing
from pathlib import Path

from engine.core import persons

FRAMEWORK = "chat_history.sqlite3"


def space_files(data_dir: Path) -> list[Path]:
    """The framework's file, then every conversations file of a person or of CarlEgid that exists."""
    data_dir = Path(data_dir)
    found = [data_dir / FRAMEWORK]
    for root in (persons.persons_root(data_dir), data_dir / persons.SYSTEM_ROOT):
        if root.is_dir():
            found += sorted(path for path in root.rglob("conversations/conversations.sqlite3") if path.is_file())
    return [path for path in found if path.is_file()]


def identity_files(data_dir: Path) -> list[Path]:
    root = persons.persons_root(data_dir)
    return sorted(root.rglob(persons.IDENTITY_FILE)) if root.is_dir() else []


def read_only(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(f"file:{urllib.parse.quote(str(path))}?mode=ro", uri=True)


def copy_sqlite(source: Path, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    with closing(read_only(source)) as src, closing(sqlite3.connect(target)) as dst:
        src.backup(dst)
    with closing(sqlite3.connect(target)) as check:
        if check.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise RuntimeError(f"the copy of {source} failed its integrity check")


def snapshot(data_dir: Path, target: Path) -> dict[str, str]:
    """Every file of space_files() and identity_files() copied under `target` at the same relative path; returns the
    manifest (relative path -> sha256), also written as MANIFEST.json."""
    data_dir, target = Path(data_dir), Path(target)
    manifest = {}
    for path in space_files(data_dir) + identity_files(data_dir):
        relative = path.relative_to(data_dir)
        copy = target / relative
        if path.suffix == ".sqlite3":
            copy_sqlite(path, copy)
        else:
            copy.parent.mkdir(parents=True, exist_ok=True)
            copy.write_bytes(path.read_bytes())
        manifest[str(relative)] = hashlib.sha256(copy.read_bytes()).hexdigest()
    (target / "MANIFEST.json").write_text(json.dumps(manifest, indent=1), encoding="utf-8")
    return manifest


def backup(data_dir: Path) -> Path:
    """The backup made before a move: <data>/backups/before_chat_spaces_<time> (never removed here)."""
    target = Path(data_dir) / "backups" / f"before_chat_spaces_{time.strftime('%Y%m%d-%H%M%S')}"
    snapshot(data_dir, target)
    return target


def integrity(path: Path) -> str:
    with closing(read_only(path)) as connection:
        return str(connection.execute("PRAGMA integrity_check").fetchone()[0])


__all__ = ["FRAMEWORK", "backup", "copy_sqlite", "identity_files", "integrity", "read_only", "snapshot", "space_files"]
