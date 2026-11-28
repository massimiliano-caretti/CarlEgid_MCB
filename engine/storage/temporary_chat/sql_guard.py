"""
SQLite writes while a temporary chat's turn runs: only the chat's own tables may change.

    the engine's databases (person_split.SplitConnection.execute / executemany): a write statement (INSERT, REPLACE,
        UPDATE, DELETE) is allowed only on a chat table: one with a conversation_id column (messages, files, runs,
        audit rows...), the conversations themselves, the chat-space registry, the tables whose foreign key leads to
        one of these or that are keyed by a run id (a run's state and events: a migrated file may lack the foreign
        key), the full-text tables of these and sqlite_sequence. A write to any other table (memories, skills,
        calendar, contacts, sessions, meta, the learnt marks):
          - inside a tool's run (temporary_scope.running_tool) raises TemporaryChatRefused: the tool fails and says so;
          - anywhere else (the turn's own bookkeeping: a memory's use counter, a session's last-seen time, a learnt
            mark) is skipped: not kept, and the turn goes on (one log line per table, the table name only).
        The chat's rows go with the chat at its end (removal.delete_rows).
    any other connection opened during the turn (a domain store's own file, sqlite3.connect): an authorizer refuses
        its writes, unless the file is inside the chat's TEMPORARY_CHAT folder.

Outside a temporary chat nothing is checked (one ContextVar read per statement).
"""

from __future__ import annotations

import os
import re
import sqlite3
import weakref

from engine.core import temporary_scope

WRITE = re.compile(r"^\s*(?:INSERT(?:\s+OR\s+\w+)?\s+INTO|REPLACE\s+INTO|UPDATE(?:\s+OR\s+\w+)?|DELETE\s+FROM)\s+"
                   r"(?:[\"`\[]?\w+[\"`\]]?\s*\.\s*)?[\"`\[]?(\w+)", re.I)
CHAT_TABLES = frozenset({"conversations", "chat_spaces", "sqlite_sequence"})
RUN_KEYS = ("run_id",)                                  # a column naming one of the chat's runs (task_runs.id)
WRITE_ACTIONS = frozenset(getattr(sqlite3, name) for name in dir(sqlite3) if name in {
    "SQLITE_INSERT", "SQLITE_UPDATE", "SQLITE_DELETE", "SQLITE_CREATE_TABLE", "SQLITE_CREATE_INDEX",
    "SQLITE_CREATE_TRIGGER", "SQLITE_CREATE_VIEW", "SQLITE_DROP_TABLE", "SQLITE_DROP_INDEX", "SQLITE_DROP_TRIGGER",
    "SQLITE_DROP_VIEW", "SQLITE_ALTER_TABLE", "SQLITE_CREATE_VTABLE", "SQLITE_DROP_VTABLE"})
_chat_tables: "weakref.WeakKeyDictionary[sqlite3.Connection, tuple[int, frozenset[str]]]" = weakref.WeakKeyDictionary()


class TemporaryChatRefused(sqlite3.OperationalError):
    """A write a temporary chat may not make: nothing is saved outside the chat."""


def refusal(table: str) -> str:
    return (f"temporary chat: nothing is saved outside this chat ({table} not written); "
            "an ordinary chat can save it")


def check(connection: sqlite3.Connection, sql: str) -> bool:
    """
    A write outside the chat's tables while a temporary chat runs: raises TemporaryChatRefused inside a tool's run,
    otherwise True (the caller skips the statement). False: run it as it is.
    """
    if not temporary_scope.active() or not isinstance(sql, str):
        return False
    found = WRITE.match(sql)
    if found is None:
        return False
    table = found.group(1).lower()
    if table in chat_tables(connection):
        return False
    tool = temporary_scope.tool_running()
    _tell(table, tool)
    if tool:
        raise TemporaryChatRefused(refusal(table))
    return True


_told: set[tuple[str, str]] = set()


def _tell(table: str, tool: str) -> None:
    """One line per table and tool: the table name and the tool are metadata, never the chat's content."""
    if (table, tool) in _told:
        return
    if len(_told) > 500:
        _told.clear()
    _told.add((table, tool))
    import logging
    logging.getLogger(__name__).info("Temporary chat: a write to %s was not kept (%s)", table, tool or "bookkeeping")


def chat_tables(connection: sqlite3.Connection) -> frozenset[str]:
    """The chat tables of the connection's databases (main and attached), computed once per connection."""
    version = sqlite3.Connection.execute(connection, "PRAGMA schema_version").fetchone()[0]
    known = _chat_tables.get(connection)
    if known is not None and known[0] == version:      # computed again after any schema change
        return known[1]

    def run(sql: str):                              # the plain execute: never this guard again
        return sqlite3.Connection.execute(connection, sql)

    schemas = [row[1] for row in run("PRAGMA database_list").fetchall() if row[1] != "temp"]
    columns: dict[str, set[str]] = {}
    parents: dict[str, set[str]] = {}
    for schema in schemas:
        for (name,) in run(f'SELECT name FROM "{schema}".sqlite_master WHERE type = \'table\'').fetchall():
            columns[name.lower()] = {row[1] for row in run(f'PRAGMA "{schema}".table_info("{name}")').fetchall()}
            parents[name.lower()] = {str(row[2]).lower() for row in
                                     run(f'PRAGMA "{schema}".foreign_key_list("{name}")').fetchall()}
    chat = set(CHAT_TABLES) | {name for name, cols in columns.items() if "conversation_id" in cols}
    if "task_runs" in chat:                         # keyed by a run of the chat, foreign key declared or not
        chat |= {name for name, cols in columns.items() if cols & set(RUN_KEYS)}
    chat |= {name for name in columns if name.startswith(tuple(f"{base}_fts" for base in chat))}
    grown = True
    while grown:                                    # a run's state and events: their key leads to a chat table
        extra = {name for name, refs in parents.items() if name not in chat and refs & chat}
        chat |= extra
        grown = bool(extra)
    _chat_tables[connection] = (version, frozenset(chat))
    return frozenset(chat)


def guard_new_connection(connection: sqlite3.Connection) -> None:
    """A connection opened while a temporary chat runs (the audit hook): its writes are refused outside the chat."""
    layout = temporary_scope.current()
    if layout is None or isinstance(connection, _engine_connection_type()):
        return
    try:
        files = [row[2] for row in connection.execute("PRAGMA database_list").fetchall() if row[2]]
    except sqlite3.Error:
        files = [""]                                # its files unknown: guarded, never taken for one in memory
    root = os.path.realpath(layout.root) + os.sep
    if all(path and os.path.realpath(path).startswith(root) for path in files):
        return                                      # in memory, or a database inside the chat's own folder

    def authorize(action, table, _column, database, trigger):
        if action in WRITE_ACTIONS and trigger is None and temporary_scope.active() and table != "sqlite_sequence" \
                and database != "temp":
            return sqlite3.SQLITE_DENY
        return sqlite3.SQLITE_OK

    connection.set_authorizer(authorize)


def _engine_connection_type():
    from engine.storage.person_split import SplitConnection
    return SplitConnection
