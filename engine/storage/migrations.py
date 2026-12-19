"""
Numbered schema migrations of CarlEgid's SQLite stores (AR-16).

Each store has an ordered list of steps, numbered 1, 2, 3...: a step brings the schema from version n - 1 to n. Rules:

  - a step is IDEMPOTENT (it checks before it changes: a column added only when missing...), so a database whose
    shape was already partly there, or that an older engine had already fixed by its open-time checks, is adopted
    without a rewrite;
  - each step runs in ITS OWN transaction (BEGIN IMMEDIATE ... COMMIT) together with the version it reaches: a crash
    between two steps leaves the database at the last completed version and the next open resumes from there;
  - the version is kept in PRAGMA user_version for a store that owns its file (the main database, a store of its own);
    the knowledge index shares the main file, so its version is a row of the main `meta` table (META_VERSION_KEY);
  - a database written by a NEWER engine (a version above the last known step) is opened as it is, never downgraded
    or reset, with a warning in the log;
  - before the first step applied to a store that already has data (version above 0), its files are copied to
    <data dir>/backups/pre_migration/ (migration_snapshot.py): a copy that fails stops the migration;
  - version 1 of every store is the set of open-time checks it had before numbered steps existed (databases from
    before AR-16 have user_version 0 and are adopted by step 1). A schema change from now on is a NEW step, never an
    edit of an old one; tests/unit/storage/test_store_migrations.py fails when a fresh store's schema differs from
    the fingerprint recorded for its last version (tests/support/store_schema_versions.json).

WAL + synchronous=NORMAL stay as each store sets them (D89).
"""

from __future__ import annotations

import logging
import sqlite3
from dataclasses import dataclass
from typing import Callable

from engine.storage import migration_snapshot
from engine.storage.sql_transaction import atomic

logger = logging.getLogger(__name__)

META_VERSION_KEY = "schema_version:{store}"


@dataclass(frozen=True)
class Step:
    """One numbered migration step: `apply(connection)` runs inside the step's transaction."""
    version: int
    name: str
    apply: Callable[[sqlite3.Connection], None]


def user_version(connection: sqlite3.Connection) -> int:
    return int(connection.execute("PRAGMA user_version").fetchone()[0])


def _set_user_version(connection: sqlite3.Connection, version: int) -> None:
    connection.execute(f"PRAGMA user_version = {int(version)}")


def meta_version(store: str) -> tuple[Callable[[sqlite3.Connection], int], Callable[[sqlite3.Connection, int], None]]:
    """Reader and writer of a store's version kept as a row of the `meta` table (a store sharing another's file)."""
    key = META_VERSION_KEY.format(store=store)

    def read(connection: sqlite3.Connection) -> int:
        row = connection.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        try:
            return int(row[0]) if row else 0
        except (TypeError, ValueError):
            return 0

    def write(connection: sqlite3.Connection, version: int) -> None:
        connection.execute("INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)", (key, str(int(version))))
    return read, write


def check_steps(steps: tuple[Step, ...] | list[Step]) -> None:
    """The steps must be numbered 1..n in order, with no gap or repetition (a programming error otherwise)."""
    numbers = [step.version for step in steps]
    if numbers != list(range(1, len(numbers) + 1)):
        raise ValueError(f"migration steps must be numbered 1..n in order, got {numbers}")


def migrate(connection: sqlite3.Connection, steps: tuple[Step, ...] | list[Step], store: str,
            read: Callable[[sqlite3.Connection], int] = user_version,
            write: Callable[[sqlite3.Connection, int], None] = _set_user_version) -> int:
    """
    Applies the steps above the database's version, each in its own transaction with the version it reaches; returns
    the version reached. Nothing is written when the database is already at the last version (or above it).
    """
    check_steps(steps)
    latest = len(steps)
    if connection.in_transaction:
        connection.commit()
    current = read(connection)
    if current > latest:
        logger.warning("%s store: schema version %d is newer than this engine's %d: opened as it is", store, current,
                       latest)
        return current
    if 0 < current < latest:                 # data an older version wrote: a way back first (migration_snapshot.py)
        migration_snapshot.take(connection, store, current, latest)
    for step in steps[current:]:
        try:
            with atomic(connection, "BEGIN IMMEDIATE"):       # rolled back on any interruption (CRIT-4)
                step.apply(connection)
                write(connection, step.version)
        except BaseException:
            logger.error("%s store: migration step %d (%s) failed: left at version %d", store, step.version,
                         step.name, step.version - 1)
            raise
        logger.info("%s store: schema at version %d (%s)", store, step.version, step.name)
    return max(current, latest)


def add_columns(connection: sqlite3.Connection, tables: dict[str, list[tuple[str, str]]]) -> None:
    """The columns of each table that are missing, added (idempotent: an existing column is left as it is)."""
    for table, columns in tables.items():
        existing = {row[1] for row in connection.execute(f"PRAGMA table_info({table})")}
        for name, sql_type in columns:
            if name not in existing:
                connection.execute(f"ALTER TABLE {table} ADD COLUMN {name} {sql_type}")


def schema_fingerprint(connection: sqlite3.Connection, exclude: set[str] | frozenset[str] = frozenset()) -> list[str]:
    """
    The schema as sorted lines "type name: column:type... / sql" (tables by their columns, the other objects by their
    whitespace-normalised SQL), SQLite's own objects and `exclude` left out: what the migration test compares.
    """
    lines = []
    schemas = [row[1] for row in connection.execute("PRAGMA database_list") if row[1] in ("main", "person")]
    objects = sorted(tuple(row) for schema in schemas for row in connection.execute(   # the person's file too
        f"SELECT type, name, sql FROM {schema}.sqlite_master WHERE name NOT LIKE 'sqlite_%'").fetchall())
    virtual = [name for _, name, sql in objects if str(sql or "").upper().startswith("CREATE VIRTUAL")]
    # the shadow tables of a full-text index belong to SQLite's FTS5 (their shape follows the SQLite build)
    shadow = {f"{name}_{suffix}" for name in virtual for suffix in ("data", "idx", "content", "docsize", "config")}
    for kind, name, sql in objects:
        if name in exclude or name in shadow:
            continue
        if kind == "table" and not str(sql or "").upper().startswith("CREATE VIRTUAL"):
            columns = sorted(f"{row[1]}:{str(row[2]).upper()}:{row[3]}:{row[4]}:{row[5]}"
                             for row in connection.execute(f"PRAGMA table_info('{name}')"))
            # constraints SQLite indexes itself (UNIQUE, PRIMARY KEY): not in sqlite_master's named objects
            implicit = sorted(f"{row[3]}:{row[2]}:" + "+".join(
                str(column[2]) for column in connection.execute(f"PRAGMA index_info('{row[1]}')"))
                for row in connection.execute(f"PRAGMA index_list('{name}')") if row[3] != "c")
            lines.append(f"table {name}: " + ", ".join(columns) + (" | " + ", ".join(implicit) if implicit else ""))
        else:
            lines.append(f"{kind} {name}: " + " ".join(str(sql or "").split()))
    return lines
