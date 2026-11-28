"""
Guarded SQLite connections for database files that are untrusted data.

Reading (open_readonly): the file is opened through a URI with mode=ro (SQLite itself refuses every write), and on
top of that
  - an authorizer allows only reads (SELECT, reading columns, functions, recursive CTEs, a short list of read-only
    PRAGMAs) and refuses everything else, ATTACH / DETACH and the functions load_extension / fts3_tokenizer included;
  - SQLITE_LIMIT_ATTACHED = 0 (no other database file can be opened through this connection), defensive mode
    (no writable schema, no shadow-table tricks), trusted_schema off (views and triggers of the file cannot call
    functions with side effects), extension loading off;
  - a deadline checked by a progress handler interrupts a statement that runs too long, cells longer than a limit
    are refused by SQLITE_LIMIT_LENGTH, rows are fetched in bounded batches by the callers.
A database in WAL mode whose folder is not writable cannot be opened with mode=ro: it is then opened immutable
(the content of an unmerged -wal file is not seen; the description says so).

Writing (open_for_writing, used only on the copy CarlEgid made or on a database the user named): the same limits
and the same refusals of ATTACH, extension loading and dangerous functions, writes allowed; VACUUM INTO (writes a
new file anywhere) is refused by the callers before the statement runs.
"""

from __future__ import annotations

import re
import sqlite3
import time
from pathlib import Path
from urllib.request import pathname2url

MAX_CELL_BYTES = 64 * 1024 * 1024        # SQLITE_LIMIT_LENGTH: longest string / blob a statement can produce
MAX_SQL_CHARS = 1_000_000                # SQLITE_LIMIT_SQL_LENGTH
PROGRESS_STEPS = 20_000                  # virtual-machine steps between two deadline checks

# PRAGMAs that only read (with or without a table argument)
READ_PRAGMAS = frozenset({
    "table_info", "table_xinfo", "table_list", "index_list", "index_info", "index_xinfo", "foreign_key_list",
    "page_count", "page_size", "encoding", "freelist_count", "user_version", "application_id", "journal_mode",
    "auto_vacuum", "collation_list", "foreign_key_check", "integrity_check", "quick_check", "schema_version",
    "data_version", "compile_options",
})
# PRAGMAs a write connection may also set (migrations keep their version in user_version)
WRITE_PRAGMAS = READ_PRAGMAS | {"foreign_keys", "defer_foreign_keys", "recursive_triggers"}
REFUSED_FUNCTIONS = frozenset({"load_extension", "fts3_tokenizer", "readfile", "writefile", "edit", "zipfile"})
READ_ACTIONS = frozenset({sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_FUNCTION,
                          getattr(sqlite3, "SQLITE_RECURSIVE", 33)})
SETTER_PRAGMAS_WITHOUT_ARGUMENT = frozenset({"user_version", "application_id", "journal_mode", "auto_vacuum",
                                             "schema_version", "page_size", "encoding"})
VACUUM_INTO = re.compile(r"\bvacuum\b[^;]*\binto\b", re.IGNORECASE)


class SqliteError(Exception):
    """A readable refusal or failure (shown to the model as is)."""


class Deadline:
    """Progress handler: interrupts the running statement after `seconds` (re-armed for every operation)."""

    def __init__(self, seconds: float):
        self.seconds = max(0.1, float(seconds))
        self.until = time.monotonic() + self.seconds
        self.expired = False

    def arm(self, seconds: float | None = None) -> None:
        self.until = time.monotonic() + (self.seconds if seconds is None else max(0.1, float(seconds)))
        self.expired = False

    def __call__(self) -> int:
        if time.monotonic() > self.until:
            self.expired = True
            return 1
        return 0


def read_authorizer(action, arg1, arg2, database, trigger):
    if action in READ_ACTIONS:
        if action == sqlite3.SQLITE_FUNCTION and str(arg2 or "").lower() in REFUSED_FUNCTIONS:
            return sqlite3.SQLITE_DENY
        return sqlite3.SQLITE_OK
    if action == sqlite3.SQLITE_PRAGMA:
        name = str(arg1 or "").lower()
        if name in READ_PRAGMAS and not (name in SETTER_PRAGMAS_WITHOUT_ARGUMENT and arg2 is not None):
            return sqlite3.SQLITE_OK
    return sqlite3.SQLITE_DENY


def write_authorizer(action, arg1, arg2, database, trigger):
    if action in (sqlite3.SQLITE_ATTACH, sqlite3.SQLITE_DETACH):
        return sqlite3.SQLITE_DENY
    if action == sqlite3.SQLITE_FUNCTION and str(arg2 or "").lower() in REFUSED_FUNCTIONS:
        return sqlite3.SQLITE_DENY
    if action == sqlite3.SQLITE_PRAGMA and str(arg1 or "").lower() not in WRITE_PRAGMAS:
        return sqlite3.SQLITE_DENY
    return sqlite3.SQLITE_OK


def _harden(connection: sqlite3.Connection, deadline: Deadline) -> None:
    if hasattr(connection, "enable_load_extension"):         # absent when Python was built without it
        connection.enable_load_extension(False)
    if hasattr(connection, "setlimit"):
        connection.setlimit(sqlite3.SQLITE_LIMIT_ATTACHED, 0)
        connection.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, MAX_CELL_BYTES)
        connection.setlimit(sqlite3.SQLITE_LIMIT_SQL_LENGTH, MAX_SQL_CHARS)
    if hasattr(connection, "setconfig"):
        connection.setconfig(sqlite3.SQLITE_DBCONFIG_DEFENSIVE, True)
        connection.setconfig(sqlite3.SQLITE_DBCONFIG_TRUSTED_SCHEMA, False)
        connection.setconfig(sqlite3.SQLITE_DBCONFIG_ENABLE_LOAD_EXTENSION, False)
    else:                                                    # Python < 3.12: the PRAGMA has the same effect
        connection.execute("PRAGMA trusted_schema = OFF")
    connection.set_progress_handler(deadline, PROGRESS_STEPS)


def _uri(path: Path, options: str) -> str:
    return "file:" + pathname2url(str(path)) + "?" + options


def open_readonly(path: Path, timeout_s: float) -> tuple[sqlite3.Connection, Deadline, str]:
    """(connection, deadline, note): note is "" or why the database was opened immutable."""
    deadline = Deadline(timeout_s)
    note = ""
    connection = None
    try:
        connection = sqlite3.connect(_uri(path, "mode=ro"), uri=True, timeout=1.0, isolation_level=None,
                                     check_same_thread=False)
        _harden(connection, deadline)
        connection.execute("SELECT count(*) FROM sqlite_master").fetchone()
    except UnicodeDecodeError as exc:                         # a damaged header or schema text
        if connection is not None:
            connection.close()
        raise SqliteError(f"not a readable SQLite database: {exc}") from None
    except sqlite3.DatabaseError as exc:
        if connection is not None:                           # opened but unusable: never left open (file handle)
            connection.close()
        if "file is not a database" in str(exc) or "malformed" in str(exc):
            raise SqliteError(f"not a readable SQLite database: {exc}") from exc
        # WAL database in a folder that cannot get its -shm file: read it as an immutable snapshot
        connection = sqlite3.connect(_uri(path, "mode=ro&immutable=1"), uri=True, timeout=1.0, isolation_level=None,
                                     check_same_thread=False)
        _harden(connection, deadline)
        note = (f"opened as an immutable snapshot ({exc}): changes still in a -wal file are not seen")
    connection.set_authorizer(read_authorizer)
    return connection, deadline, note


def open_for_writing(path: Path, timeout_s: float) -> tuple[sqlite3.Connection, Deadline]:
    deadline = Deadline(timeout_s)
    connection = sqlite3.connect(str(path), timeout=5.0, isolation_level=None, check_same_thread=False)
    _harden(connection, deadline)
    connection.set_authorizer(write_authorizer)
    return connection, deadline


def run_guarded(connection: sqlite3.Connection, deadline: Deadline, sql: str, parameters=(), seconds=None):
    """execute() with the deadline re-armed; an interruption becomes a readable SqliteError."""
    deadline.arm(seconds)
    try:
        return connection.execute(sql, parameters)
    except sqlite3.DatabaseError as exc:
        raise _readable(exc, deadline) from exc


def _readable(exc: Exception, deadline: Deadline) -> SqliteError:
    text = str(exc)
    if deadline.expired or "interrupted" in text:
        return SqliteError(f"stopped after {deadline.seconds:g} s (time limit): make the query cheaper "
                           "(LIMIT, a WHERE on an indexed column) or raise sqlite.query_timeout_s")
    if "not authorized" in text or "prohibited" in text:
        return SqliteError(f"refused: {text} (reading allows only SELECT / read-only PRAGMAs; no ATTACH, no "
                           "extensions; writes only with edit_sqlite)")
    if "readonly" in text or "read-only" in text:
        return SqliteError(f"refused: the database is open read-only ({text}); writes only with edit_sqlite")
    return SqliteError(text)


def fetch(cursor, deadline: Deadline, limit: int) -> tuple[list, bool]:
    """At most `limit` rows and whether there were more."""
    try:
        rows = cursor.fetchmany(limit + 1)
    except sqlite3.DatabaseError as exc:
        raise _readable(exc, deadline) from exc
    return rows[:limit], len(rows) > limit


def quote_identifier(name: str) -> str:
    return '"' + str(name).replace('"', '""') + '"'


def split_statements(script: str) -> list[str]:
    """The statements of a script, split where sqlite3.complete_statement says one ends (triggers, strings kept)."""
    statements, buffer = [], ""
    for piece in script.split(";"):
        buffer += piece + ";"
        if sqlite3.complete_statement(buffer):
            text = buffer.strip()
            if text.strip(";").strip():
                statements.append(text)
            buffer = ""
    if buffer.strip(" \n\t;"):
        statements.append(buffer.rstrip(";").strip())
    return statements
