"""
Description and read-only queries of a SQLite database (through guard.open_readonly).

describe_database(): header facts (SQLite version that wrote it, page size, pages, encoding, journal mode,
user_version / application_id), then per table: columns (type, NOT NULL, default, primary key), row count (counted
under a per-table time limit: a huge table says "count stopped"), indexes (columns, unique, partial), foreign keys,
triggers, the first rows; views with their SQL; virtual tables with their module. Everything bounded: tables
described in detail, rows shown, cell characters, total characters.

run_query(): ONE read-only statement (SELECT / WITH / a read PRAGMA / EXPLAIN), positional or named parameters,
at most max_rows rows (the text says when there were more), the time limit of the connection.
"""

from __future__ import annotations

import csv
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path

from engine.formats.sqlite.guard import SqliteError, fetch, open_readonly, quote_identifier, run_guarded

CELL_CHARS = 60
MAX_TEXT_CHARS = 60_000
COUNT_TIMEOUT_S = 5.0
# Tables a virtual table keeps its data in (fts3/4/5, rtree): <virtual>_<suffix>
SHADOW_SUFFIXES = ("data", "idx", "content", "docsize", "config", "segments", "segdir", "stat", "node", "rowid",
                   "parent")


@dataclass
class TableInfo:
    name: str
    kind: str                                   # table | view | virtual
    sql: str = ""
    columns: list[dict] = field(default_factory=list)
    rows: int | None = None                     # None = not counted (time limit / error)
    count_note: str = ""
    indexes: list[str] = field(default_factory=list)
    foreign_keys: list[str] = field(default_factory=list)
    sample: tuple[list[str], list[tuple]] | None = None
    error: str = ""
    flags: list[str] = field(default_factory=list)  # STRICT, WITHOUT ROWID (PRAGMA table_list, SQLite 3.37+)


@dataclass
class DatabaseInfo:
    header: list[str]
    tables: list[TableInfo]
    triggers: list[str]
    notes: list[str]

    def table_counts(self) -> dict[str, int | None]:
        return {t.name: t.rows for t in self.tables if t.kind != "view"}


def cell_text(value, limit: int = CELL_CHARS) -> str:
    if value is None:
        return "NULL"
    if isinstance(value, bytes):
        return f"<blob {len(value)} bytes>"
    if isinstance(value, float):
        text = repr(value) if not value.is_integer() or abs(value) >= 1e15 else str(int(value)) + ".0"
    else:
        text = str(value)
    text = text.replace("\n", "\\n").replace("\r", "")
    return text if len(text) <= limit else text[:limit - 1] + "…"


def rows_table(names: list[str], rows: list[tuple]) -> str:
    """A plain text table: header, separator, rows (cells shortened)."""
    cells = [[cell_text(v) for v in row] for row in rows]
    shown = [cell_text(n, 30) for n in names]
    widths = [max([len(shown[i])] + [len(r[i]) for r in cells]) for i in range(len(names))]
    lines = [" | ".join(n.ljust(w) for n, w in zip(shown, widths)), "-+-".join("-" * w for w in widths)]
    lines += [" | ".join(c.ljust(w) for c, w in zip(row, widths)) for row in cells]
    return "\n".join(lines)


def _header(connection, deadline, path: Path) -> list[str]:
    def pragma(name):
        try:
            return run_guarded(connection, deadline, f"PRAGMA {name}").fetchone()[0]
        except (SqliteError, TypeError):
            return None

    with open(path, "rb") as handle:
        raw = handle.read(100)
    written_by = int.from_bytes(raw[96:100], "big") if len(raw) >= 100 else 0
    version = f"{written_by // 1_000_000}.{written_by // 1000 % 1000}.{written_by % 1000}" if written_by else "?"
    page_size, pages = pragma("page_size") or 0, pragma("page_count") or 0
    facts = [f"written by SQLite {version}", f"page size {page_size}", f"{pages} pages",
             f"{(page_size * pages) / 1024:.1f} KB", f"encoding {pragma('encoding') or '?'}",
             f"journal {pragma('journal_mode') or '?'}"]
    for name in ("user_version", "application_id"):
        value = pragma(name)
        if value:
            facts.append(f"{name} {value}")
    free = pragma("freelist_count")
    if free:
        facts.append(f"{free} free pages")
    return [f"SQLite database ({', '.join(facts)})"]


def _columns(connection, deadline, name: str) -> list[dict]:
    rows = run_guarded(connection, deadline, f"PRAGMA table_xinfo({quote_identifier(name)})").fetchall()
    return [{"name": r[1], "type": r[2] or "", "notnull": bool(r[3]), "default": r[4], "pk": int(r[5] or 0),
             "hidden": int(r[6] or 0)} for r in rows]


def column_text(column: dict) -> str:
    parts = [str(column["name"])]
    if column["type"]:
        parts.append(column["type"])
    if column["pk"]:
        parts.append("PRIMARY KEY" if column["pk"] == 1 else f"PK#{column['pk']}")
    if column["notnull"]:
        parts.append("NOT NULL")
    if column["default"] is not None:
        parts.append(f"DEFAULT {cell_text(column['default'], 30)}")
    if column["hidden"] in (2, 3):
        parts.append("GENERATED")
    return " ".join(parts)


def _indexes(connection, deadline, name: str) -> list[str]:
    result = []
    for row in run_guarded(connection, deadline, f"PRAGMA index_list({quote_identifier(name)})").fetchall():
        index_name, unique, origin, partial = row[1], bool(row[2]), row[3], bool(row[4])
        columns = [r[2] if r[2] is not None else "<expression>" for r in run_guarded(
            connection, deadline, f"PRAGMA index_info({quote_identifier(index_name)})").fetchall()]
        kind = {"pk": "primary key", "u": "unique constraint"}.get(origin, "unique" if unique else "")
        result.append(f"{index_name} ({', '.join(str(c) for c in columns)})" + (f" {kind}" if kind else "")
                      + (" partial" if partial else ""))
    return result


def _foreign_keys(connection, deadline, name: str) -> list[str]:
    keys: dict[int, list] = {}
    for row in run_guarded(connection, deadline, f"PRAGMA foreign_key_list({quote_identifier(name)})").fetchall():
        keys.setdefault(row[0], []).append(row)
    result = []
    for rows in keys.values():
        source = ", ".join(str(r[3]) for r in rows)
        target = ", ".join(str(r[4]) if r[4] is not None else "?" for r in rows)
        actions = [f"ON {verb} {action}" for verb, action in (("UPDATE", rows[0][5]), ("DELETE", rows[0][6]))
                   if action and action != "NO ACTION"]
        result.append(f"({source}) -> {rows[0][2]}({target})" + (" " + " ".join(actions) if actions else ""))
    return result


def _table_flags(connection, deadline) -> dict[str, list[str]]:
    """Table name -> [STRICT, WITHOUT ROWID] as they apply (empty on SQLite before 3.37, which lacks table_list)."""
    try:
        rows = run_guarded(connection, deadline, "PRAGMA main.table_list").fetchall()
    except (SqliteError, sqlite3.Error):
        return {}
    return {row[1]: [flag for flag, on in (("STRICT", row[5]), ("WITHOUT ROWID", row[4])) if on]
            for row in rows if len(row) >= 6 and row[2] == "table"}


def _count(connection, deadline, name: str, seconds: float) -> tuple[int | None, str]:
    try:
        row = run_guarded(connection, deadline, f"SELECT count(*) FROM {quote_identifier(name)}",
                          seconds=seconds).fetchone()
        return int(row[0]), ""
    except SqliteError as exc:
        text = str(exc)
        return None, "count stopped (time limit)" if "time limit" in text else f"not counted: {text[:120]}"


def _sample(connection, deadline, name: str, rows: int) -> tuple[list[str], list[tuple]]:
    cursor = run_guarded(connection, deadline, f"SELECT * FROM {quote_identifier(name)} LIMIT {int(rows)}")
    found, _ = fetch(cursor, deadline, rows)
    return [d[0] for d in cursor.description or []], found


def inspect_database(path: Path, *, timeout_s: float = 30.0, sample_rows: int = 5, max_tables: int = 100,
                     count_timeout_s: float = COUNT_TIMEOUT_S) -> DatabaseInfo:
    connection, deadline, note = open_readonly(path, timeout_s)
    try:
        header = _header(connection, deadline, path)
        notes = [note] if note else []
        try:
            entries = run_guarded(connection, deadline,
                                  "SELECT type, name, tbl_name, sql FROM sqlite_master ORDER BY type, name").fetchall()
        except sqlite3.DatabaseError as exc:     # a damaged schema (text that is not UTF-8...)
            raise SqliteError(f"damaged database schema: {exc}") from None
        tables: list[TableInfo] = []
        triggers: list[str] = []
        for kind, name, table_name, sql in entries:
            sql = sql or ""
            if kind == "trigger":
                triggers.append(f"{name} on {table_name}")
            elif kind == "view":
                tables.append(TableInfo(name, "view", sql))
            elif kind == "table":
                virtual = sql.upper().lstrip().startswith("CREATE VIRTUAL TABLE")
                tables.append(TableInfo(name, "virtual" if virtual else "table", sql))
        # SQLite's own tables and the shadow tables of virtual tables (fts / rtree: shown through the virtual table)
        shadows = {f"{t.name}_{suffix}".lower() for t in tables if t.kind == "virtual" for suffix in SHADOW_SUFFIXES}
        hidden = [t for t in tables if t.kind == "table" and t.name.lower() in shadows]
        if hidden:
            notes.append(f"{len(hidden)} shadow tables of the virtual tables not listed")
        internal = {t.name for t in hidden} | {t.name for t in tables if t.name.startswith("sqlite_")}
        described = [t for t in tables if t.name not in internal]
        if len(described) > max_tables:
            notes.append(f"{len(described)} tables and views: the first {max_tables} described")
        flags = _table_flags(connection, deadline)
        for table in described[:max_tables]:
            table.flags = flags.get(table.name, [])
            try:
                table.columns = _columns(connection, deadline, table.name)
                if table.kind == "table":
                    table.indexes = _indexes(connection, deadline, table.name)
                    table.foreign_keys = _foreign_keys(connection, deadline, table.name)
                if table.kind != "view":
                    table.rows, table.count_note = _count(connection, deadline, table.name, count_timeout_s)
                if sample_rows > 0:
                    table.sample = _sample(connection, deadline, table.name, sample_rows)
            except SqliteError as exc:              # a virtual table of a module not compiled in, a broken view...
                table.error = str(exc)[:200]
        return DatabaseInfo(header, described, triggers, notes)
    finally:
        connection.close()


def describe_info(info: DatabaseInfo, path: Path | None = None) -> str:
    lines = list(info.header)
    if path is not None:
        lines.insert(0, f"File: {path}")
    lines += [f"Note: {n}" for n in info.notes]
    real = [t for t in info.tables if t.kind != "view"]
    views = [t for t in info.tables if t.kind == "view"]
    lines.append(f"\nTables ({len(real)}):" if real else "\nNo tables.")
    for table in real:
        count = f"{table.rows:,} rows" if table.rows is not None else table.count_note or "rows not counted"
        module = ""
        if table.kind == "virtual":
            module = " virtual (" + table.sql.split("USING", 1)[-1].strip().split("(")[0].strip() + ")"
        flags = f" ({', '.join(table.flags)})" if table.flags else ""
        lines.append(f"  {table.name}{module}{flags}: {count}")
        if table.columns:
            lines.append("    columns: " + ", ".join(column_text(c) for c in table.columns))
        if table.indexes:
            lines.append("    indexes: " + "; ".join(table.indexes))
        if table.foreign_keys:
            lines.append("    foreign keys: " + "; ".join(table.foreign_keys))
        if table.error:
            lines.append(f"    (not read: {table.error})")
        if table.sample and table.sample[1]:
            lines.append("    first rows:")
            lines += ["      " + line for line in rows_table(*table.sample).splitlines()]
    if views:
        lines.append(f"\nViews ({len(views)}):")
        for view in views:
            sql = " ".join(view.sql.split())
            lines.append(f"  {view.name}: {sql[:300]}{'…' if len(sql) > 300 else ''}")
            if view.error:
                lines.append(f"    (not readable: {view.error})")
    if info.triggers:
        lines.append(f"\nTriggers ({len(info.triggers)}): " + "; ".join(info.triggers[:40]))
    lines.append("\nQuery it with query_sqlite (read-only, one SELECT per call); change it with edit_sqlite (on a copy "
                 "in the chat's outputs folder unless the user names the database to change).")
    text = "\n".join(lines)
    return text if len(text) <= MAX_TEXT_CHARS else text[:MAX_TEXT_CHARS] + "\n[... description cut ...]"


def short_description(path: Path, timeout_s: float = 5.0) -> str:
    """One line for an uploaded database: tables with their row counts, views."""
    info = inspect_database(path, timeout_s=timeout_s, sample_rows=0, max_tables=40, count_timeout_s=1.0)
    real = [t for t in info.tables if t.kind != "view"]
    views = [t for t in info.tables if t.kind == "view"]
    parts = [f"{t.name} ({t.rows:,} rows)" if t.rows is not None else t.name for t in real[:12]]
    more = f", +{len(real) - 12} more" if len(real) > 12 else ""
    text = f"SQLite database: {len(real)} tables" + (": " + ", ".join(parts) + more if parts else "")
    if views:
        text += f"; {len(views)} view" + ("s" if len(views) > 1 else "")
    return text


@dataclass
class QueryResult:
    columns: list[str]
    rows: list[tuple]
    more: bool


def run_query(path: Path, sql: str, parameters=None, *, max_rows: int = 200, timeout_s: float = 30.0) -> QueryResult:
    sql = str(sql or "").strip()
    if not sql:
        raise SqliteError("empty query")
    if not sqlite3.complete_statement(sql if sql.endswith(";") else sql + ";"):
        raise SqliteError("incomplete SQL statement")
    connection, deadline, _ = open_readonly(path, timeout_s)
    try:
        values = parameters if isinstance(parameters, (dict, list, tuple)) else ()
        try:
            cursor = run_guarded(connection, deadline, sql, values)
        except SqliteError:
            raise
        except sqlite3.Error as exc:                 # several statements, wrong number of parameters
            raise SqliteError(str(exc)) from exc
        rows, more = fetch(cursor, deadline, max(1, int(max_rows)))
        return QueryResult([d[0] for d in cursor.description or []], rows, more)
    finally:
        connection.close()


def export_query_csv(path: Path, sql: str, parameters, target: Path, *, max_rows: int, timeout_s: float) -> int:
    """All rows of a read-only query (at most max_rows) written as CSV; returns the rows written."""
    result = run_query(path, sql, parameters, max_rows=max_rows, timeout_s=timeout_s)
    with open(target, "w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(result.columns)
        for row in result.rows:
            writer.writerow([f"<blob {len(v)} bytes>" if isinstance(v, bytes) else v for v in row])
    return len(result.rows)
