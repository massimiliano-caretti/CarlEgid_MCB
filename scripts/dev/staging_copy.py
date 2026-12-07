"""
The data-folder half of scripts/dev/staging.py: the live data folder copied into a staging copy without ever being
changed (a database is never opened by SQLite there), the live path rewritten in the copy, and what would reach the
owner's devices from the copy removed from it (docs/STAGING.md).
"""

from __future__ import annotations

import os
import shutil
import sqlite3
import time
from contextlib import closing
from pathlib import Path


class StagingError(RuntimeError):
    """A refusal or a failure, explained in plain words."""


# Never copied: PID files (a stop would find the live processes), logs, KV-cache slot files, SQLite side files
SKIP_TOP = {"run", "logs", "llamacpp_slots"}
SKIP_NAMES = {"llamacpp-server.log"}
SKIP_SUFFIXES = ("-wal", "-shm", "-journal", ".lock", ".pid")
TEXT_SUFFIXES = {".json", ".jsonl", ".yaml", ".yml", ".sh", ".txt", ".md", ".toml", ".csv", ".ini", ".cfg", ".py"}
MAX_REWRITE_BYTES = 20 * 1024 * 1024
SQLITE_HEADER = b"SQLite format 3\x00"
SNAPSHOT_ATTEMPTS = 10



def is_sqlite(path: Path) -> bool:
    try:
        with path.open("rb") as handle:
            return handle.read(16) == SQLITE_HEADER
    except OSError:
        return False


def _stat(*paths: Path) -> tuple:
    return tuple((p.stat().st_size, p.stat().st_mtime_ns) if p.exists() else None for p in paths)


def snapshot_sqlite(source: Path, target: Path) -> None:
    """
    A consistent copy of a database the live engine may be writing, made WITHOUT opening it: even a read-only SQLite
    connection would create -wal / -shm files in the live folder. The database and its -wal file are copied as bytes
    until no write happened during the copy (same size and time before and after), then the COPY is opened, its WAL
    folded in and checked.
    """
    wal = source.with_name(source.name + "-wal")
    target_wal = target.with_name(target.name + "-wal")
    for _ in range(SNAPSHOT_ATTEMPTS):
        before = _stat(source, wal)
        shutil.copyfile(source, target)
        if wal.exists():
            shutil.copyfile(wal, target_wal)
        else:
            target_wal.unlink(missing_ok=True)
        if _stat(source, wal) == before:
            break
        time.sleep(0.2)
    else:
        raise StagingError(f"{source.name} changed during every copy attempt: retry when the live engine is quieter")
    with closing(sqlite3.connect(target)) as copy:
        check = copy.execute("PRAGMA quick_check").fetchone()[0]
        copy.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        copy.execute("PRAGMA journal_mode=DELETE")   # the copy stands alone: no WAL file to carry around
    target.with_name(target.name + "-shm").unlink(missing_ok=True)
    if check != "ok":
        raise StagingError(f"the copy of {source.name} is not consistent ({check}): retry")


def copy_data(source: Path, target: Path) -> dict:
    """The live data folder copied into target; what was copied, skipped and how."""
    report = {"files": 0, "bytes": 0, "sqlite": [], "skipped": [], "symlinks_skipped": []}
    for folder, dirs, files in os.walk(source, followlinks=False):
        here = Path(folder)
        relative = here.relative_to(source)
        if relative == Path("."):
            for name in sorted(set(dirs) & SKIP_TOP):
                report["skipped"].append(name + "/")
            dirs[:] = [d for d in dirs if d not in SKIP_TOP]
        for name in list(dirs):
            if (here / name).is_symlink():
                report["symlinks_skipped"].append(str(relative / name))
                dirs.remove(name)
        (target / relative).mkdir(parents=True, exist_ok=True)
        for name in files:
            src = here / name
            dst = target / relative / name
            rel = str(relative / name)
            if name in SKIP_NAMES or name.endswith(SKIP_SUFFIXES):
                report["skipped"].append(rel)
                continue
            if src.is_symlink():
                report["symlinks_skipped"].append(rel)
                continue
            if is_sqlite(src):
                snapshot_sqlite(src, dst)
                report["sqlite"].append(rel)
            else:
                shutil.copy2(src, dst)
            report["files"] += 1
            report["bytes"] += dst.stat().st_size
    return report


def rewrite_text_files(root: Path, old: str, new: str) -> list[str]:
    changed = []
    for path in root.rglob("*"):
        if not path.is_file() or path.is_symlink() or path.suffix.lower() not in TEXT_SUFFIXES:
            continue
        if path.stat().st_size > MAX_REWRITE_BYTES:
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        if old in text:
            path.write_text(text.replace(old, new), encoding="utf-8")
            changed.append(str(path.relative_to(root)))
    return changed


def drop_push_subscriptions(path: Path) -> int:
    """
    The copied devices' Web Push subscriptions removed from the COPY: an unattended staging turn that asks a permission
    would otherwise notify the owner's real phone (the push service is wired whatever the features say).
    """
    with closing(sqlite3.connect(path)) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'push_subscriptions'").fetchone():
            return 0
        with db:
            return max(db.execute("DELETE FROM push_subscriptions").rowcount, 0)


def rewrite_sqlite(path: Path, old: str, new: str) -> int:
    """The live data path replaced in every text value of the copied database (FTS shadow tables follow by trigger)."""
    changed = 0
    with closing(sqlite3.connect(path)) as db:
        with db:
            rows = db.execute("SELECT name, sql FROM sqlite_master WHERE type = 'table'").fetchall()
            virtual = [name for name, sql in rows if "VIRTUAL TABLE" in (sql or "").upper()]
            for name, sql in rows:
                if name.startswith("sqlite_") or name in virtual or any(name.startswith(v + "_") for v in virtual):
                    continue
                quoted = '"' + name.replace('"', '""') + '"'
                for column in db.execute(f"PRAGMA table_info({quoted})").fetchall():
                    col = '"' + str(column[1]).replace('"', '""') + '"'
                    cursor = db.execute(f"UPDATE {quoted} SET {col} = replace({col}, ?, ?) "
                                        f"WHERE typeof({col}) = 'text' AND instr({col}, ?) > 0", (old, new, old))
                    changed += max(cursor.rowcount, 0)
        db.execute("VACUUM")                        # no deleted page keeps the old text either
    return changed
