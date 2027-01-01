"""
Writes to a SQLite database, all in ONE transaction (nothing is kept when an operation fails):

  {"op": "sql", "sql": "CREATE TABLE ...; INSERT ..."}            statements of a script, in order
  {"op": "sql_file", "path": "migrations/002_add_index.sql"}      a migration file applied as a script
  {"op": "import_csv", "path": "x.csv", "table": "t", "mode": "create|append|replace"}
                                                                  header row = column names, delimiter sniffed,
                                                                  column types inferred (INTEGER / REAL / TEXT)
  {"op": "import_parquet", ...}                                   the same from a CSV the caller converted
                                                                  (pyarrow lives in the agent's environment)

The target is prepared by the tool: a copy made with SQLite's backup API (consistent also for a WAL database) in the
chat's outputs folder, a new empty database, or the user's own database after a backup copy. Every statement goes
through guard.open_for_writing (no ATTACH, no extensions, time limit) and VACUUM INTO is refused. The SQL executed
is returned as a migration script (imports as their CREATE TABLE plus a comment with the row count) so the same
change can be reviewed and applied elsewhere.
"""

from __future__ import annotations

import csv
import re
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path

from engine.formats.sqlite.guard import (VACUUM_INTO, SqliteError, _readable, open_for_writing, open_readonly,
                                   quote_identifier, split_statements, write_authorizer)

MAX_IMPORT_ROWS = 5_000_000
MAX_SCRIPT_CHARS = 2_000_000
CSV_SNIFF_BYTES = 64 * 1024
IMPORT_MODES = ("create", "append", "replace")
OPERATIONS = ("sql", "sql_file", "import_csv", "import_parquet")


@dataclass
class WriteResult:
    log: list[str] = field(default_factory=list)
    migration: list[str] = field(default_factory=list)
    statements: int = 0
    changes: int = 0


def copy_database(source: Path, target: Path, timeout_s: float) -> None:
    """A consistent copy (SQLite backup API from a read-only connection: also the content of a -wal file)."""
    connection, _, _ = open_readonly(source, timeout_s)
    try:
        connection.set_authorizer(None)            # the backup reads pages, it runs no SQL of the file
        destination = sqlite3.connect(str(target))
        try:
            connection.backup(destination)
        finally:
            destination.close()
    except sqlite3.DatabaseError as exc:
        raise SqliteError(f"database not copied: {exc}") from exc
    finally:
        connection.close()


def check_statement(statement: str) -> None:
    if VACUUM_INTO.search(statement):
        raise SqliteError("refused: VACUUM INTO writes a new database file elsewhere; the result is already a "
                          "new file in the chat's outputs folder")


def _column_type(values: list[str]) -> str:
    present = [v for v in values if v != ""]
    if not present:
        return "TEXT"
    if all(re.fullmatch(r"[+-]?\d{1,18}", v) for v in present):
        return "INTEGER"
    try:
        for value in present:
            float(value)
        return "REAL"
    except ValueError:
        return "TEXT"


def _converted(value: str, kind: str):
    if value == "":
        return None
    if kind == "INTEGER":
        return int(value)
    if kind == "REAL":
        return float(value)
    return value


def read_csv(path: Path) -> tuple[list[str], list[list[str]]]:
    with open(path, "r", encoding="utf-8-sig", errors="replace", newline="") as handle:
        head = handle.read(CSV_SNIFF_BYTES)
        handle.seek(0)
        try:
            dialect = csv.Sniffer().sniff(head, delimiters=",;\t|")
        except csv.Error:
            dialect = csv.excel
        reader = csv.reader(handle, dialect)
        header = next(reader, None)
        if not header:
            raise SqliteError(f"{path.name}: empty CSV (no header row)")
        rows = []
        for row in reader:
            if len(rows) >= MAX_IMPORT_ROWS:
                raise SqliteError(f"{path.name}: more than {MAX_IMPORT_ROWS:,} rows: import it in parts")
            if row:
                rows.append(row)
    names, seen = [], set()
    for index, name in enumerate(header):
        name = name.strip() or f"column{index + 1}"
        base, number = name, 2
        while name.lower() in seen:
            name, number = f"{base}_{number}", number + 1
        seen.add(name.lower())
        names.append(name)
    return names, rows


def _table_exists(connection, name: str) -> bool:
    row = connection.execute("SELECT 1 FROM sqlite_master WHERE type IN ('table', 'view') AND name = ?",
                             (name,)).fetchone()
    return row is not None


def import_rows(connection, table: str, names: list[str], rows: list[list[str]], mode: str, source: str,
                result: WriteResult) -> None:
    if mode not in IMPORT_MODES:
        raise SqliteError(f"import mode must be one of {', '.join(IMPORT_MODES)}")
    width = len(names)
    rows = [(row + [""] * width)[:width] for row in rows]
    exists = _table_exists(connection, table)
    if mode == "create" and exists:
        raise SqliteError(f"table {table} exists already: use mode append or replace")
    if mode == "append" and not exists:
        mode = "create"
    if mode == "replace" and exists:
        statement = f"DROP TABLE {quote_identifier(table)}"
        connection.execute(statement)
        result.migration.append(statement + ";")
    if mode in ("create", "replace"):
        types = [_column_type([row[i] for row in rows[:10000]]) for i in range(width)]
        columns = ", ".join(f"{quote_identifier(n)} {t}" for n, t in zip(names, types))
        statement = f"CREATE TABLE {quote_identifier(table)} ({columns})"
        connection.execute(statement)
        result.migration.append(statement + ";")
    else:
        existing = {r[1].lower(): (r[2] or "").upper() for r in
                    connection.execute(f"PRAGMA table_info({quote_identifier(table)})").fetchall()}
        missing = [n for n in names if n.lower() not in existing]
        if missing:
            raise SqliteError(f"table {table} has no columns {missing}: use mode replace or rename the CSV columns")
        types = ["INTEGER" if "INT" in existing[n.lower()] else "REAL" if any(
            k in existing[n.lower()] for k in ("REAL", "FLOA", "DOUB", "NUM", "DEC")) else "TEXT" for n in names]
        types = [t if _column_type([row[i] for row in rows[:10000]]) != "TEXT" else "TEXT"
                 for i, t in enumerate(types)]
    marks = ", ".join("?" for _ in names)
    insert = (f"INSERT INTO {quote_identifier(table)} ({', '.join(quote_identifier(n) for n in names)}) "
              f"VALUES ({marks})")
    try:
        connection.executemany(insert, ([_converted(v, t) for v, t in zip(row, types)] for row in rows))
    except ValueError as exc:
        raise SqliteError(f"{source}: a value does not match its column type: {exc}") from exc
    result.migration.append(f"-- {len(rows)} rows imported into {table} from {source}")
    result.log.append(f"imported {len(rows):,} rows into {table} ({mode}) from {source}")
    result.changes += len(rows)


def run_script(connection, script: str, source: str, result: WriteResult) -> None:
    if len(script) > MAX_SCRIPT_CHARS:
        raise SqliteError(f"{source}: script longer than {MAX_SCRIPT_CHARS:,} characters")
    statements = split_statements(script)
    if not statements:
        raise SqliteError(f"{source}: no SQL statement")
    for statement in statements:
        check_statement(statement)
        match = re.match(r"\s*(\w+)", statement)     # "COMMIT;" is COMMIT too (review 2026-10-29)
        head = match.group(1).upper() if match else ""
        if head in ("BEGIN", "COMMIT", "END", "ROLLBACK", "SAVEPOINT", "RELEASE"):
            continue                                # the whole edit is one transaction already
        before = connection.total_changes
        try:
            connection.execute(statement)
        except sqlite3.Error as exc:
            raise SqliteError(f"{source}: {short_sql(statement)} -> {exc}") from exc
        result.statements += 1
        result.changes += connection.total_changes - before
        result.migration.append(statement if statement.rstrip().endswith(";") else statement + ";")
    result.log.append(f"{source}: {len(statements)} statements")


def _edit_authorizer(action, arg1, arg2, database, trigger):
    """write_authorizer, and no transaction control from the scripts: a COMMIT / ROLLBACK / SAVEPOINT the head-word
    skip misses (behind a comment) would end the edit's one transaction and keep half of it (review 2026-10-29)."""
    if action in (sqlite3.SQLITE_TRANSACTION, sqlite3.SQLITE_SAVEPOINT):
        return sqlite3.SQLITE_DENY
    return write_authorizer(action, arg1, arg2, database, trigger)


def short_sql(statement: str, limit: int = 160) -> str:
    text = " ".join(statement.split())
    return text if len(text) <= limit else text[:limit - 1] + "…"


def apply_operations(target: Path, operations: list[dict], resolve, timeout_s: float,
                     parquet_to_csv=None) -> WriteResult:
    """
    Applies the operations to `target` in one transaction. resolve(text) -> Path of a file named by an operation;
    parquet_to_csv(path) -> Path of a CSV with the same rows (the agent environment converts it).
    """
    result = WriteResult()
    connection, deadline = open_for_writing(target, timeout_s)
    try:
        deadline.arm()
        connection.execute("BEGIN IMMEDIATE")
        connection.set_authorizer(_edit_authorizer)
        for number, operation in enumerate(operations, 1):
            if not isinstance(operation, dict):
                raise SqliteError(f"operation {number}: an object with op is expected")
            kind = str(operation.get("op") or "")
            if kind not in OPERATIONS:
                raise SqliteError(f"operation {number}: op must be one of {', '.join(OPERATIONS)}")
            if kind == "sql":
                run_script(connection, str(operation.get("sql") or ""), f"operation {number}", result)
            elif kind == "sql_file":
                path = resolve(str(operation.get("path") or ""))
                if not path.is_file():
                    raise SqliteError(f"operation {number}: migration file not found: {path}")
                result.migration.append(f"-- from {path.name}")
                run_script(connection, path.read_text(encoding="utf-8-sig", errors="replace"), path.name, result)
            else:
                path = resolve(str(operation.get("path") or ""))
                if not path.is_file():
                    raise SqliteError(f"operation {number}: file not found: {path}")
                table = str(operation.get("table") or re.sub(r"\W+", "_", path.stem).strip("_") or "imported")
                mode = str(operation.get("mode") or "create").lower()
                csv_path = path
                if kind == "import_parquet":
                    if parquet_to_csv is None:
                        raise SqliteError("Parquet import is not available here")
                    csv_path = parquet_to_csv(path)
                names, rows = read_csv(csv_path)
                import_rows(connection, table, names, rows, mode, path.name, result)
        connection.set_authorizer(write_authorizer)
        if not connection.in_transaction:
            raise SqliteError("the edit's transaction was ended by a statement: nothing kept")
        connection.execute("COMMIT")
    except SqliteError:
        _rollback(connection)
        raise
    except sqlite3.Error as exc:
        _rollback(connection)
        raise _readable(exc, deadline) from exc
    finally:
        connection.close()
    return result


def _rollback(connection) -> None:
    try:
        connection.set_authorizer(write_authorizer)
        connection.execute("ROLLBACK")
    except sqlite3.Error:
        pass


def migration_text(result: WriteResult, source: str) -> str:
    lines = [f"-- Migration written by CarlEgid (edit_sqlite) for {source}",
             "-- Apply it with: sqlite3 your.db < this_file.sql (it runs in one transaction)", "BEGIN;"]
    lines += result.migration
    lines.append("COMMIT;")
    return "\n".join(lines) + "\n"

