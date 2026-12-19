"""
Shared SQLite connection and schema definition.

Main tables:
  - conversations          : one row per chat (title, model, archiving)
  - messages               : user, assistant and tool messages, in order
  - files                  : uploaded or generated files, linked to a chat
  - conversation_summaries : short-term memory (summary of the old part)
  - working_memory         : the agent's working memory, per chat
  - memories (+ fts)       : long-term memory (per user; NULL = guest)
  - users / sessions       : optional accounts (name + password) and sign-in sessions
  - audit_log              : log of the actions performed by the agent

Schema version: PRAGMA user_version, raised by the numbered steps of main_migrations.py (engine/storage/migrations.py,
AR-16); a schema change is a new step there, never an edit of SCHEMA alone.
"""

from __future__ import annotations

import os
import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Iterator

from engine.storage.main_migrations import (  # noqa: F401 - re-exported: the names stay importable here
    LEGACY_VALUES, LEGACY_VALUES_MIGRATED_KEY, MAIN_STEPS, PERFORMANCE_INDEXES,
)
from engine.storage import person_split
from engine.storage.migrations import migrate, user_version
from engine.storage.sql_transaction import atomic
from engine.core.perf.lock_stats import TimedLock

from engine.storage.schema import (  # noqa: F401 - re-exported: the names stay importable here
    MESSAGE_FTS_KEY, MESSAGE_FTS_ROLES, MESSAGE_FTS_SQL, SCHEMA,
)


def _create_private(path: Path) -> None:
    """A new database file made empty and 0600 before SQLite opens it (SR26-10: SQLite gives its -wal, -shm and
    -journal files the database's mode); an existing file keeps its mode."""
    try:
        os.close(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
    except OSError:                                        # it exists (or cannot be made here: SQLite says why)
        pass


class Database:
    """Thread-safe wrapper of a SQLite connection."""

    def __init__(self, db_file: Path, person_file: Path | None = None):
        """`person_file`: the person's own conversations file, attached (person_split.py); None or the same file = one
        file, as before."""
        db_file.parent.mkdir(parents=True, exist_ok=True)
        _create_private(db_file)
        self._file = db_file
        self.person_file = Path(person_file) if person_file and Path(person_file) != Path(db_file) else None
        if self.person_file is not None:
            self.split_moved = person_split.split_legacy(db_file, self.person_file)   # the single file of before
        # a person file made now, beside a framework file already migrated (a new main legacy profile: the first
        # restart of a new installation): its tables come from SCHEMA, without the steps' columns
        self._new_person_file = self.person_file is not None and not self.person_file.exists()
        self._connection = sqlite3.connect(db_file, check_same_thread=False, factory=person_split.SplitConnection)
        self._connection.row_factory = sqlite3.Row
        if self.person_file is not None:
            self.person_file.parent.mkdir(parents=True, exist_ok=True)
            _create_private(self.person_file)
            person_split.attach(self._connection, self.person_file)
        self._connection.execute("PRAGMA foreign_keys = ON")
        # its row read at once: an unread writing statement stays "in progress" while its cursor lives (a frame kept
        # alive by a profiler or a stack snapshot), and every COMMIT on the connection fails until it is gone
        self._connection.execute("PRAGMA journal_mode = WAL").fetchone()
        # WAL + NORMAL: a commit is not synced to disk one by one (the WAL is synced at each checkpoint). A power cut
        # can lose the last commits but never corrupts the database; much faster on slow disks.
        self._connection.execute("PRAGMA synchronous = NORMAL")
        self._connection.executescript(SCHEMA)
        self._apply_migrations()
        # Reentrant: a query run while inside a transaction of the same thread does not block
        self._lock = TimedLock("database", __file__)      # P2-4: waits and holds per caller, measured
        # Incremented when the whole content is replaced (restore): caches built on the data are dropped
        self.generation = 0

    @property
    def lock(self) -> TimedLock:
        """The lock every statement runs under."""
        return self._lock

    def _apply_migrations(self) -> None:
        """
        The numbered migration steps above the database's PRAGMA user_version (main_migrations.MAIN_STEPS, each in its
        own transaction; AR-16), then the message full-text index (it depends on the SQLite build, so checked at
        every open).
        """
        migrated_before = user_version(self._connection) > 0
        migrate(self._connection, MAIN_STEPS, "main")
        if self._new_person_file:
            if migrated_before:                   # the steps again, on the new person file (idempotent elsewhere)
                migrate(self._connection, MAIN_STEPS, "person file", read=person_split.person_version,
                        write=person_split.set_person_version)
            else:                                 # made together with the framework's file: the steps ran on both
                person_split.set_person_version(self._connection, len(MAIN_STEPS))
        self.message_fts = self._ensure_message_fts()

    def _ensure_message_fts(self) -> bool:
        """
        Creates the full-text index of the messages (and fills it once for the existing chats).
        False when this SQLite has no FTS5: the chat archive then searches with LIKE.
        """
        try:
            with atomic(self._connection) as connection:          # rolled back on any interruption (CRIT-4)
                for statement in MESSAGE_FTS_SQL:
                    connection.execute(statement)
                if not connection.execute("SELECT 1 FROM meta WHERE key = ?", (MESSAGE_FTS_KEY,)).fetchone():
                    connection.execute("DELETE FROM messages_fts")
                    connection.execute(
                        f"""INSERT INTO messages_fts(rowid, content) SELECT seq, content FROM messages
                            WHERE role IN {MESSAGE_FTS_ROLES} AND content != ''""")
                    connection.execute("INSERT INTO meta (key, value) VALUES (?, '1')", (MESSAGE_FTS_KEY,))
            return True
        except sqlite3.OperationalError as exc:
            import logging
            logging.getLogger(__name__).warning("Full-text index of the chats not available (%s): searching with LIKE", exc)
            return False

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        """Runs a block of statements atomically and one at a time: committed together, or rolled back on ANY
        interruption, a CancelledError included (CRIT-4, engine/storage/sql_transaction.py)."""
        with self._lock, atomic(self._connection) as connection:
            yield connection

    def migrate(self, steps, store: str) -> int:
        """
        Numbered steps of ANOTHER store kept in this file (the knowledge index): its version is a `meta` row
        (migrations.meta_version), PRAGMA user_version being the main schema's. Returns the version reached.
        """
        from engine.storage.migrations import meta_version

        read, write = meta_version(store)
        with self._lock:
            return migrate(self._connection, steps, store, read=read, write=write)

    def query(self, sql: str, params: tuple = ()) -> list[sqlite3.Row]:
        with self._lock:
            return self._connection.execute(sql, params).fetchall()

    def backup_to(self, target: Path) -> None:
        """Consistent copy into another file, through its OWN connection (WAL snapshot): never holds the engine's lock.
        The framework's file only: the person file is copied with its profile's folder (backup_manifest "accounts")."""
        with closing(sqlite3.connect(self._file)) as source, closing(sqlite3.connect(target)) as destination:
            source.backup(destination)

    def restore_from(self, source: sqlite3.Connection) -> None:
        """Replaces the content of the database with that of another connection (restore)."""
        with self._lock:
            if self.person_file is not None:
                self._connection.execute(f"DETACH DATABASE {person_split.SCHEMA_NAME}")
            source.backup(self._connection)
            if self.person_file is not None:
                if person_split.has_table(self._connection, "conversations"):
                    # an archive of the single file of before: its person tables replace the current ones (the
                    # current file is kept beside, and the restore made a safety backup of everything before)
                    self.person_file.replace(self.person_file.with_name(self.person_file.name + ".before_restore"))
                    for suffix in ("-wal", "-shm"):
                        Path(str(self.person_file) + suffix).unlink(missing_ok=True)
                    person_split.split_legacy(self._file, self.person_file)
                person_split.attach(self._connection, self.person_file)
            self.generation += 1
            # A backup made by an older version may lack the newer tables: create them, then migrate as at startup
            self._connection.executescript(SCHEMA)
            self._apply_migrations()

    def checkpoint(self) -> tuple[int, int, int]:
        """
        Copies the write-ahead log into the database and truncates it (run daily: the -wal file stops growing and
        the synced state catches up). Returns SQLite's (busy, log pages, pages checkpointed).
        """
        with self._lock:
            row = self._connection.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
        return tuple(row) if row else (0, 0, 0)

    def close(self) -> None:
        with self._lock:                  # never under a statement of a worker thread (a segmentation fault otherwise)
            self._connection.close()
