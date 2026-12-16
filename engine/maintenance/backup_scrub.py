"""
Temporary chats never enter a backup.

A temporary chat's own folders are already left out of every backup (backup_manifest.py, TEMPORARY_CHAT). Its rows,
though, live in the same SQLite files as every other chat, and a backup taken while it was open used to keep them
(docs/TEMPORARY_CHAT.md). Each SQLite snapshot written into an archive is scrubbed here first: every row naming a
temporary chat (or one of its runs) goes, through the very removal the CANC button uses
(engine/storage/temporary_chat/removal.py: secure_delete, full-text indexes optimized), then the copy is vacuumed so
no freed page keeps their bytes. Only the backup's copy is changed; the live files are never touched.
"""

from __future__ import annotations

import logging
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterable, Iterator

from engine.storage.temporary_chat.removal import delete_rows
from engine.storage.temporary_chat.wipe import _search

logger = logging.getLogger(__name__)


class _Copy:
    """The few calls delete_rows needs, over a plain connection to the backup's copy."""

    def __init__(self, connection: sqlite3.Connection):
        self.connection = connection

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        with self.connection:
            yield self.connection


def temporary_ids(connection: sqlite3.Connection) -> set[str]:
    """The temporary chats named in this file's conversations table (none when it has no such table)."""
    try:
        columns = {row[1] for row in connection.execute('PRAGMA table_info("conversations")').fetchall()}
        if "temporary" not in columns:
            return set()
        return {str(row[0]) for row in connection.execute("SELECT id FROM conversations WHERE temporary = 1")}
    except sqlite3.Error:
        return set()


def _has_table(connection: sqlite3.Connection, name: str) -> bool:
    return connection.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (name,)).fetchone() \
        is not None


def scrub(snapshot: Path, known: Iterable[str] = ()) -> int:
    """Removes every temporary chat's rows from a backup's SQLite copy; the number of chats removed (0: untouched)."""
    connection = sqlite3.connect(snapshot)
    try:
        ids = set(known) | temporary_ids(connection)
        if not ids:
            return 0
        removed = 0
        copy = _Copy(connection)
        has_chats = _has_table(connection, "conversations")
        for conversation_id in sorted(ids):
            rows = delete_rows(copy, conversation_id)
            if has_chats:                              # the chat's own row (the live end removes it with the chat)
                with connection:
                    connection.execute("PRAGMA secure_delete = ON")
                    rows += connection.execute("DELETE FROM conversations WHERE id = ?", (conversation_id,)).rowcount
            removed += 1 if rows else 0
        if removed:
            left = _search(connection, sorted(ids))
            if left:
                logger.warning("Backup: %d table(s) of a copy still name a temporary chat", len(left))
            connection.execute("VACUUM")
        return removed
    finally:
        connection.close()


__all__ = ["scrub", "temporary_ids"]
