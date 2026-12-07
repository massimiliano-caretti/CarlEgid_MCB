"""
The chats of a new installation's first session, kept when its owner's own person takes over. Only with
storage.legacy_persons on (the rollback to the legacy profiles): engine/app/main.py and the backup restore call it then;
off, the Entity's chats stay in the data folder's own file and nothing is moved.

A legacy installation started on the neutral default person (legacy_ids.PLACEHOLDERS: owned by nobody, a stand-in,
its folder made by the earlier person setup), so every chat of its first session (the sign-up, the owner's first
person, his first turns) is written to the stand-in's conversations file. The owner's own reference person binds at the next start
(person_roles.resolve) and her conversations file is new: the whole first session was out of sight (found by the
fresh-installation check, tests/integration/fresh_install).

adopt(data_dir, main_id) moves the stand-in's file to the new main person's place, once: only from the unowned
stand-in, only to an owned person whose file does not exist yet, never the framework's own file. Nothing is deleted.
restore_into_main(data_dir, main_id, archive) does the same for a backup made before that move (its chats are in the
stand-in's file of the archive): they are written into the main person's file, as the restore of every other file.
"""

from __future__ import annotations

import logging
import os
import sqlite3
from contextlib import closing
from pathlib import Path

from engine.core import legacy_ids, persons

logger = logging.getLogger(__name__)
STAND_IN = legacy_ids.PLACEHOLDERS["main"]["id"]
SIDE_FILES = ("-wal", "-shm", "-journal")


def _holds_chats(path: Path) -> bool:
    """True when the file has a conversation; its write-ahead log folded in first (the move is then one file)."""
    try:
        with closing(sqlite3.connect(path, timeout=5.0)) as connection:
            connection.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            return connection.execute("SELECT 1 FROM conversations LIMIT 1").fetchone() is not None
    except sqlite3.Error:
        return False


def _pair(data_dir: Path, main_id: str) -> tuple[Path, Path] | None:
    """(the stand-in's conversations file, the main person's) when the main person is an owned one and the stand-in
    is nobody's, else None."""
    if main_id == STAND_IN:
        return None
    found = persons.folders(data_dir)
    if STAND_IN not in found or main_id not in found:
        return None
    if persons.identity(found[STAND_IN], STAND_IN).owner or not persons.identity(found[main_id], main_id).owner:
        return None                                    # a real person's chats, or a main person nobody owns
    source = persons.layout(found[STAND_IN], STAND_IN).conversations_file
    target = persons.layout(found[main_id], main_id).conversations_file
    framework = Path(data_dir) / "chat_history.sqlite3"
    return None if framework in (source, target) or source == target else (source, target)


def _files(data_dir: Path, main_id: str) -> tuple[Path, Path] | None:
    pair = _pair(data_dir, main_id)
    return pair if pair and pair[0].is_file() and not pair[1].exists() else None


def adopt(data_dir: Path, main_id: str) -> Path | None:
    """Moves the stand-in's chats to `main_id`'s conversations file when they belong there; returns the new path."""
    files = _files(Path(data_dir), main_id)
    if files is None or not _holds_chats(files[0]):
        return None
    source, target = files
    target.parent.mkdir(parents=True, exist_ok=True)
    os.replace(source, target)
    for suffix in SIDE_FILES:                          # left over only when the checkpoint could not run
        side = source.with_name(source.name + suffix)
        if side.exists():
            os.replace(side, target.with_name(target.name + suffix))
    logger.info("The chats of the first session moved from the default person to %s: %s", main_id, target)
    return target


def restore_into_main(data_dir: Path, main_id: str, archive: Path) -> Path | None:
    """A restored archive (extracted in `archive`, the data folder's layout) made before the move: its stand-in's
    chats written into the main person's file (open connections stay valid). Returns that file, or None."""
    data_dir = Path(data_dir)
    pair = _pair(data_dir, main_id)
    if pair is None:
        return None
    source, target = (Path(archive) / path.relative_to(data_dir) for path in pair)
    if target.exists() or not source.is_file() or not _holds_chats(source):
        return None                                    # the archive holds her own file, or no first-session chat
    with closing(sqlite3.connect(f"{source.resolve().as_uri()}?mode=ro", uri=True)) as snapshot, \
            closing(sqlite3.connect(pair[1])) as destination:
        snapshot.backup(destination)               # through the backup API, as every restored SQLite file
    logger.info("Restore: the first session's chats of the archive written into %s's file", main_id)
    return pair[1]
