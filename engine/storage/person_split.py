"""
The person's conversations in a database of her own, attached to the framework's (2026-11-05, the owner: her chats
and her memories go with her; accounts and keys stay with the framework).

The framework's file (chat_history.sqlite3) keeps accounts, sessions, API keys, scheduled tasks, notifications, the
audit log, knowledge, statistics. The person's file (<her folder>/conversations/conversations.sqlite3, persons.py) is
ATTACHed to the same connection AS "person" and holds PERSON_TABLES: her conversations and everything tied to them by
a foreign key (SQLite never links two files), and her long-term memories. Queries name tables without a schema and
SQLite finds each in the one file that has it, so no store changes; only the statements that CREATE a person table,
its index or its trigger are given the "person." schema here (SplitConnection), and a table's existence is asked of
both files (has_table). Without a person file nothing is rewritten: one file, as before.
"""

from __future__ import annotations

import re
import sqlite3

from engine.core import temporary_scope

SKIPPED = "SELECT 0 WHERE 0"           # a write a temporary chat does not keep: an empty cursor in its place
SCHEMA_NAME = "person"
PERSON_TABLES = frozenset({
    # her conversations and what a foreign key ties to them
    "conversations", "messages", "messages_fts", "files", "turn_notes", "step_notes", "conversation_summaries",
    "working_memory", "investigations", "sensitive_chats", "shared_links", "canvas_documents", "canvas_versions",
    "chat_topics", "conversation_exchanges", "turn_journal", "task_chat_settings", "task_runs", "task_events",
    "task_state", "vc_blocks", "vc_items", "vc_chunks", "conversation_imports", "workflow_examples",
    # her long-term memories (and the table a migration rebuilds them in), with their history (P32)
    "memories", "memories_fts", "memories_rebuilt", "messages_fts_vocab", "memory_versions",
})
_NAME = r'["`\[]?(\w+)["`\]]?'
# a statement that creates a table, index or trigger (the only ones rewrite() changes), or alters a table
_CREATES = re.compile(r"\bCREATE\s+(?:VIRTUAL\s+|UNIQUE\s+)?(?:TABLE|INDEX|TRIGGER)\b", re.IGNORECASE)
_ALTERS = re.compile(r"\bALTER\s+TABLE\b", re.IGNORECASE)
_TABLE = re.compile(r"(\bCREATE\s+(?:VIRTUAL\s+)?TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?)" + _NAME, re.IGNORECASE)
_INDEX = re.compile(r"(\bCREATE\s+(?:UNIQUE\s+)?INDEX\s+(?:IF\s+NOT\s+EXISTS\s+)?)" + _NAME + r"(\s+ON\s+)" + _NAME,
                    re.IGNORECASE)
_TRIGGER = re.compile(r"(\bCREATE\s+TRIGGER\s+(?:IF\s+NOT\s+EXISTS\s+)?)" + _NAME +
                      r"(\s+(?:BEFORE\s+|AFTER\s+|INSTEAD\s+OF\s+)?(?:INSERT|UPDATE(?:\s+OF\s+[\w\s,]+?)?|DELETE)\s+ON\s+)"
                      + _NAME, re.IGNORECASE)


def rewrite(sql: str) -> str:
    """`sql` with every CREATE of a person table, index or trigger put in the person schema."""
    if not _CREATES.search(sql):              # most statements (an INSERT naming created_at is not a CREATE)
        return sql
    sql = _TABLE.sub(lambda m: f"{m.group(1)}{SCHEMA_NAME}.{m.group(2)}" if m.group(2).lower() in PERSON_TABLES
                     else m.group(0), sql)
    sql = _INDEX.sub(lambda m: f"{m.group(1)}{SCHEMA_NAME}.{m.group(2)}{m.group(3)}{m.group(4)}"
                     if m.group(4).lower() in PERSON_TABLES else m.group(0), sql)
    return _TRIGGER.sub(lambda m: f"{m.group(1)}{SCHEMA_NAME}.{m.group(2)}{m.group(3)}{m.group(4)}"
                        if m.group(4).lower() in PERSON_TABLES else m.group(0), sql)


def changes_schema(sql: str) -> bool:
    """Whether a statement may create or alter a table, index or trigger."""
    return bool(_CREATES.search(sql) or _ALTERS.search(sql))


class SplitConnection(sqlite3.Connection):
    """
    A connection whose CREATE statements of person tables go to the attached person file (split=True). `schema_hook`
    (the chat spaces' router, engine/storage/chat_spaces.py): called after a statement that may have changed the
    schema, so the other spaces get the same tables and columns; None = nothing called (one space).
    """
    split = False
    schema_hook = None

    def execute(self, sql, *args, **kwargs):  # noqa: D102
        if temporary_scope.active():                 # a temporary chat's turn: only its own tables (sql_guard.py)
            from engine.storage.temporary_chat.sql_guard import check
            if check(self, sql):
                return super().execute(SKIPPED)
        if not self.split:
            return super().execute(sql, *args, **kwargs)
        cursor = super().execute(rewrite(sql), *args, **kwargs)
        if self.schema_hook is not None and changes_schema(sql):
            self.schema_hook()
        return cursor

    def executemany(self, sql, *args, **kwargs):  # noqa: D102
        if temporary_scope.active():
            from engine.storage.temporary_chat.sql_guard import check
            if check(self, sql):
                return super().execute(SKIPPED)
        return super().executemany(rewrite(sql) if self.split else sql, *args, **kwargs)

    def executescript(self, sql, *args, **kwargs):  # noqa: D102
        if not self.split:
            return super().executescript(sql, *args, **kwargs)
        cursor = super().executescript(rewrite(sql), *args, **kwargs)
        if self.schema_hook is not None and changes_schema(sql):
            self.schema_hook()
        return cursor


def _objects(connection: sqlite3.Connection) -> list[tuple[str, str, str]]:
    return [tuple(row) for row in connection.execute(
        "SELECT type, name, coalesce(sql, '') FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'")]


def _person_owned(name: str, objects: list[tuple[str, str, str]]) -> bool:
    """A person table, or a shadow table of one of her full-text indexes (messages_fts_data...)."""
    if name in PERSON_TABLES:
        return True
    return any(name.startswith(f"{table}_") for table in PERSON_TABLES
               if any(kind == "table" and found == table and sql.upper().startswith("CREATE VIRTUAL")
                      for kind, found, sql in objects))


def _drop(connection: sqlite3.Connection, names: list[str]) -> None:
    virtual = {name for _, name, sql in _objects(connection) if sql.upper().startswith("CREATE VIRTUAL")}
    for name in sorted(names, key=lambda item: (not item.endswith("_vocab"), item not in virtual, item)):
        if connection.execute("SELECT 1 FROM sqlite_master WHERE name = ?", (name,)).fetchone():
            connection.execute(f'DROP TABLE "{name}"')


def split_legacy(db_file, person_file) -> dict | None:
    """
    The first open of a person file beside a framework file that still holds her tables (the single file of before
    2026-11-05): the whole file is copied by the SQLite backup API, then each copy keeps only what is its own, both
    checked (integrity_check) before the framework's loses her tables. Returns the rows moved per table, or None when
    nothing was to move (her file already holds her tables, or the framework's has none).
    """
    from contextlib import closing
    from pathlib import Path

    db_file, person_file = Path(db_file), Path(person_file)
    if not db_file.exists():
        return None
    with closing(sqlite3.connect(db_file)) as framework:
        objects = _objects(framework)
        hers = [name for _, name, _ in objects if _person_owned(name, objects)]
        if "conversations" not in hers:
            # not the single file of before (that always holds her conversations): at most a person table a later
            # release moved to her file (conversation_imports), which its own numbered step moves
            return None
        if person_file.exists():
            with closing(sqlite3.connect(person_file)) as existing:
                if _objects(existing):
                    raise RuntimeError(f"{db_file} still holds person tables and {person_file} holds tables too: "
                                       "not split twice (restore one of them first)")
        person_file.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(person_file)) as person:
            framework.backup(person)
            person.execute("PRAGMA foreign_keys = OFF")
            _drop(person, [name for _, name, _ in objects if not _person_owned(name, objects)])
            person.commit()
            moved = {name: person.execute(f'SELECT count(*) FROM "{name}"').fetchone()[0]
                     for name in hers if name in PERSON_TABLES}
            if person.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise RuntimeError(f"{person_file}: the split copy failed its integrity check")
        for name, count in moved.items():
            if framework.execute(f'SELECT count(*) FROM "{name}"').fetchone()[0] != count:
                raise RuntimeError(f"{name}: the split copy does not hold every row")
        framework.execute("PRAGMA foreign_keys = OFF")
        _drop(framework, hers)
        framework.commit()
        if framework.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise RuntimeError(f"{db_file}: the framework's file failed its integrity check after the split")
        framework.execute("VACUUM")
    return moved


def attach(connection: sqlite3.Connection, person_file) -> None:
    connection.execute(f"ATTACH DATABASE ? AS {SCHEMA_NAME}", (str(person_file),))
    connection.execute(f"PRAGMA {SCHEMA_NAME}.journal_mode = WAL").fetchone()   # read: never left in progress
    connection.execute(f"PRAGMA {SCHEMA_NAME}.synchronous = NORMAL")
    if isinstance(connection, SplitConnection):
        connection.split = True


def attached(connection: sqlite3.Connection) -> bool:
    return any(row[1] == SCHEMA_NAME for row in connection.execute("PRAGMA database_list").fetchall())


def has_table(connection: sqlite3.Connection, name: str) -> bool:
    """Whether a table (or view) exists in the framework's file or the person's."""
    schemas = ["main"] + ([SCHEMA_NAME] if attached(connection) else [])
    return any(connection.execute(f"SELECT 1 FROM {schema}.sqlite_master WHERE type IN ('table', 'view') AND name = ?",
                                  (name,)).fetchone() for schema in schemas)


def table_sql(connection: sqlite3.Connection, name: str) -> str | None:
    """The CREATE statement of a table, from whichever file holds it."""
    schemas = ["main"] + ([SCHEMA_NAME] if attached(connection) else [])
    for schema in schemas:
        row = connection.execute(f"SELECT sql FROM {schema}.sqlite_master WHERE type = 'table' AND name = ?",
                                 (name,)).fetchone()
        if row:
            return row[0]
    return None


def table_names(connection: sqlite3.Connection) -> set[str]:
    schemas = ["main"] + ([SCHEMA_NAME] if attached(connection) else [])
    return {row[0] for schema in schemas
            for row in connection.execute(f"SELECT name FROM {schema}.sqlite_master WHERE type = 'table'")}


__all__ = ["PERSON_TABLES", "SCHEMA_NAME", "SplitConnection", "attach", "attached", "has_table", "rewrite",
           "split_legacy", "table_names", "table_sql"]
