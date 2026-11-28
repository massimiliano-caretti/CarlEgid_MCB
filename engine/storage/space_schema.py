"""
The schema of a chat space beside the default one (engine/storage/chat_spaces.py).

A space's file is attached AS "person" like the default space's (person_split.py), so it must hold the same person
tables with the same columns. SCHEMA alone is not enough: the numbered steps and the stores (TaskStore, the virtual
context archive...) added tables and columns after it, and PRAGMA user_version (the framework file's) says they all
ran. So a space's schema is COPIED from another space's file:

  - the tables, full-text indexes, indexes and triggers it lacks, from their sqlite_master SQL (the FTS shadow tables
    are made by their index); a full-text index made beside rows already there is filled from them;
  - the columns a table lacks, by ALTER TABLE ADD COLUMN from PRAGMA table_info (type, NOT NULL, default).

Nothing is ever dropped or rewritten. A space's own version is its file's user_version: a new file is at the last
step once copied; an older one (made by an earlier engine) runs the numbered steps above its version on its own
connection (idempotent: on the framework's tables, already migrated, they do nothing), so a later step that changes
rows of a person table reaches every space too.
"""

from __future__ import annotations

import logging
import re
import sqlite3

from engine.storage.migrations import migrate
from engine.storage.person_split import SCHEMA_NAME
from engine.storage.schema import MESSAGE_FTS_ROLES

logger = logging.getLogger(__name__)

S = SCHEMA_NAME
_HEAD = re.compile(r"""^\s*(CREATE\s+(?:UNIQUE\s+)?(?:VIRTUAL\s+)?(?:TABLE|INDEX|TRIGGER)\s+)(?:IF\s+NOT\s+EXISTS\s+)?"""
                   r"""(?:["'`\[]?\w+["'`\]]?\s*\.\s*)?["'`\[]?\w+["'`\]]?""", re.IGNORECASE)
FTS_SHADOWS = ("data", "idx", "content", "docsize", "config")
# a full-text index made beside rows already there: how it is filled (an external-content index: 'rebuild')
FTS_FILL = {"messages_fts": ("messages", f"INSERT INTO {S}.messages_fts(rowid, content) SELECT seq, content FROM "
                                         f"{S}.messages WHERE role IN {MESSAGE_FTS_ROLES} AND content != ''")}
_CONTENT = re.compile(r"""\bcontent\s*=\s*['"]?(\w+)""", re.IGNORECASE)
_ORDER = {"table": 0, "virtual": 1, "index": 2, "trigger": 3}


def _raw(connection: sqlite3.Connection, sql: str, params: tuple = ()) -> sqlite3.Cursor:
    """A statement run as it is: no person-schema rewrite, no schema hook (person_split.SplitConnection)."""
    return sqlite3.Connection.execute(connection, sql, params)


def schema_version(connection: sqlite3.Connection) -> int:
    """SQLite's counter of the space file's schema changes (cheap: read from the file's header)."""
    return int(_raw(connection, f"PRAGMA {S}.schema_version").fetchone()[0])


def space_version(connection: sqlite3.Connection) -> int:
    return int(_raw(connection, f"PRAGMA {S}.user_version").fetchone()[0])


def set_space_version(connection: sqlite3.Connection, version: int) -> None:
    _raw(connection, f"PRAGMA {S}.user_version = {int(version)}")


def objects(connection: sqlite3.Connection) -> dict[str, tuple[str, str, str]]:
    """{name: (kind, table, sql)} of the space file's own objects: kind table | virtual | index | trigger (SQLite's
    own and the FTS shadow tables left out)."""
    rows = _raw(connection, f"SELECT type, name, tbl_name, sql FROM {S}.sqlite_master WHERE sql IS NOT NULL "
                            "AND name NOT LIKE 'sqlite_%'").fetchall()
    virtual = {row[1] for row in rows if str(row[3]).upper().startswith("CREATE VIRTUAL")}
    shadows = {f"{name}_{suffix}" for name in virtual for suffix in FTS_SHADOWS}
    return {name: ("virtual" if name in virtual else kind, table, sql) for kind, name, table, sql in rows
            if name not in shadows}


def _qualified(sql: str, name: str) -> str:
    """The CREATE statement of an object, made for the space file and harmless when the object exists."""
    return _HEAD.sub(lambda match: f'{match.group(1)}IF NOT EXISTS {S}."{name}"', sql, count=1)


def _columns(connection: sqlite3.Connection, table: str) -> list[tuple]:
    return _raw(connection, f"PRAGMA {S}.table_info(\"{table}\")").fetchall()


def _column_sql(column: tuple) -> str:
    _, name, sql_type, not_null, default, _ = column
    return (f'"{name}" {sql_type}'.rstrip() + (" NOT NULL" if not_null else "")
            + (f" DEFAULT {default}" if default is not None else ""))


def _fill(connection: sqlite3.Connection, name: str, sql: str, with_rows: set[str]) -> None:
    """A full-text index just made in a space whose indexed table already holds rows: filled from them."""
    if name in FTS_FILL:
        table, fill = FTS_FILL[name]
        if table in with_rows:
            _raw(connection, fill)
        return
    found = _CONTENT.search(sql)
    if found and found.group(1) in with_rows and "fts5vocab" not in sql.lower():
        _raw(connection, f'INSERT INTO {S}."{name}"("{name}") VALUES (\'rebuild\')')


def copy_schema(source: sqlite3.Connection, target: sqlite3.Connection) -> list[str]:
    """
    What the target space's file lacks of the source's (module docstring), added; returns what was added ("name" for
    an object, "table.column" for a column). Never drops or changes what the target has.
    """
    have, want = objects(target), objects(source)
    rows_before = {name for name, (kind, _, _) in have.items() if kind == "table"
                   and _raw(target, f'SELECT 1 FROM {S}."{name}" LIMIT 1').fetchone()}
    added: list[str] = []
    for name, (kind, table, sql) in sorted(want.items(), key=lambda item: (_ORDER.get(item[1][0], 9), item[0])):
        if name in have:
            if kind == "table":
                present = {column[1] for column in _columns(target, name)}
                for column in _columns(source, name):
                    if column[1] in present:
                        continue
                    try:
                        _raw(target, f'ALTER TABLE {S}."{name}" ADD COLUMN {_column_sql(column)}')
                        added.append(f"{name}.{column[1]}")
                    except sqlite3.OperationalError as exc:      # a primary key / NOT NULL without default column
                        logger.warning("chat space: column %s.%s not added (%s)", name, column[1], exc)
            continue
        _raw(target, _qualified(sql, name))
        added.append(name)
        if kind == "virtual" and rows_before:
            _fill(target, name, sql, rows_before)
    if target.in_transaction:
        target.commit()
    return added


def prepare(target: sqlite3.Connection, source: sqlite3.Connection, steps) -> int:
    """
    A space's file ready to serve: the source space's schema copied, then (a file that already held chats) the
    numbered steps above its own version; returns the version reached.
    """
    fresh = "conversations" not in objects(target)
    copy_schema(source, target)
    if fresh:
        set_space_version(target, len(steps))
        return len(steps)
    return migrate(target, steps, "chat space", read=space_version, write=set_space_version)


__all__ = ["copy_schema", "objects", "prepare", "schema_version", "set_space_version", "space_version"]
