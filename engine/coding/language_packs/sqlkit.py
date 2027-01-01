"""
SQL helpers of the SQL language pack (engine/tools/code/language_packs.py, sql_database): deterministic code, never the
model's guesses.

  sqlite_schema(path)            tables, columns, keys, foreign keys and indexes of a SQLite file, read through the
                                 read-only guard (engine/formats/sqlite/guard.py: mode=ro, authorizer refusing every write)
  ddl_schema(text)               the same from CREATE TABLE statements of a .sql script (migrations, dumps)
  prisma_schema(text)            the same from a Prisma schema
  mermaid_er(tables)             an ER diagram (Mermaid erDiagram) of a schema, for create_diagram / the answer
  explain_sqlite(path, sql)      EXPLAIN QUERY PLAN of one read-only statement
  index_advice(path, sql, dir)   full scans of the plan + the filtered / joined columns without an index; each
                                 suggested index is VERIFIED on a copy of the database (the plan must switch to it),
                                 the original is never touched
  review_sql(text)               a static safety review: DROP / TRUNCATE, DELETE / UPDATE without WHERE, dropped
                                 columns, grants, SELECT *, NOT IN with a subquery, a migration without a transaction
  DUCKDB_SCRIPT                  the agent-side script that reads a DuckDB / Parquet / CSV file READ-ONLY (duckdb runs
                                 in the agent's Python, sandboxed)
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

MAX_VERIFY_BYTES = 512 * 1024 * 1024      # larger databases: the suggestion is given unverified (copy too costly)


@dataclass
class Column:
    name: str
    type: str = ""
    pk: bool = False
    notnull: bool = False


@dataclass
class ForeignKey:
    columns: list[str]
    table: str
    references: list[str]


@dataclass
class Table:
    name: str
    columns: list[Column] = field(default_factory=list)
    foreign_keys: list[ForeignKey] = field(default_factory=list)
    indexes: list[tuple[str, list[str]]] = field(default_factory=list)      # (name, columns)

    def column(self, name: str) -> Column | None:
        return next((c for c in self.columns if c.name.lower() == name.lower()), None)


# --------------------------------------------------------------------------- #
# Schemas
# --------------------------------------------------------------------------- #

def sqlite_schema(path: Path, timeout_s: float = 30.0) -> list[Table]:
    from engine.formats.sqlite.guard import open_readonly, quote_identifier, run_guarded

    connection, deadline, _ = open_readonly(path, timeout_s)
    try:
        names = [row[0] for row in run_guarded(
            connection, deadline, "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' "
                                  "ORDER BY name").fetchall()]
        tables = []
        for name in names:
            quoted = quote_identifier(name)
            table = Table(name)
            for row in run_guarded(connection, deadline, f"PRAGMA table_info({quoted})").fetchall():
                table.columns.append(Column(str(row[1]), str(row[2] or ""), bool(row[5]), bool(row[3])))
            keys: dict[int, ForeignKey] = {}
            for row in run_guarded(connection, deadline, f"PRAGMA foreign_key_list({quoted})").fetchall():
                key = keys.setdefault(row[0], ForeignKey([], str(row[2]), []))
                key.columns.append(str(row[3]))
                key.references.append(str(row[4]) if row[4] is not None else "")
            table.foreign_keys = list(keys.values())
            for row in run_guarded(connection, deadline, f"PRAGMA index_list({quoted})").fetchall():
                columns = [str(r[2]) for r in run_guarded(
                    connection, deadline, f"PRAGMA index_info({quote_identifier(row[1])})").fetchall()]
                table.indexes.append((str(row[1]), columns))
            pk = [c.name for c in table.columns if c.pk]
            if pk:
                table.indexes.append(("(primary key)", pk))
            tables.append(table)
        return tables
    finally:
        connection.close()


IDENT = r'[`"\[]?([\w$]+)[`"\]]?'
CREATE_TABLE = re.compile(r"CREATE\s+(?:TEMP(?:ORARY)?\s+)?TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?(?:" + IDENT + r"\.)?"
                          + IDENT + r"\s*\(", re.IGNORECASE)
CONSTRAINT_WORDS = ("constraint", "primary", "foreign", "unique", "check", "key", "index", "exclude")


def _body(text: str, start: int) -> str:
    """The text inside the parentheses that open at `start` (balanced; quotes respected)."""
    depth, index, quote = 0, start, ""
    while index < len(text):
        char = text[index]
        if quote:
            if char == quote:
                quote = ""
        elif char in "'\"`":
            quote = char
        elif char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
            if depth == 0:
                return text[start + 1:index]
        index += 1
    return text[start + 1:]


def _split_top(body: str) -> list[str]:
    parts, depth, current, quote = [], 0, [], ""
    for char in body:
        if quote:
            quote = "" if char == quote else quote
        elif char in "'\"`":
            quote = char
        elif char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
        elif char == "," and depth == 0:
            parts.append("".join(current).strip())
            current = []
            continue
        current.append(char)
    if "".join(current).strip():
        parts.append("".join(current).strip())
    return parts


def _names(text: str) -> list[str]:
    return [re.sub(r'[`"\[\]]', "", part).strip().split()[0] for part in text.split(",") if part.strip()]


def ddl_schema(text: str) -> list[Table]:
    """Tables of the CREATE TABLE statements of a SQL script (comments removed; ALTER TABLE ... FOREIGN KEY too)."""
    text = re.sub(r"--[^\n]*|/\*.*?\*/", "", text, flags=re.DOTALL)
    tables: dict[str, Table] = {}
    for match in CREATE_TABLE.finditer(text):
        table = Table(match.group(2))
        for item in _split_top(_body(text, match.end() - 1)):
            words = item.split()
            if not words:
                continue
            head = words[0].lower()
            reference = re.search(r"REFERENCES\s+(?:" + IDENT + r"\.)?" + IDENT + r"\s*(?:\(([^)]*)\))?", item,
                                  re.IGNORECASE)
            if head in CONSTRAINT_WORDS:
                if re.search(r"PRIMARY\s+KEY", item, re.IGNORECASE):
                    inner = re.search(r"PRIMARY\s+KEY\s*\(([^)]*)\)", item, re.IGNORECASE)
                    for name in _names(inner.group(1)) if inner else []:
                        column = table.column(name)
                        if column:
                            column.pk = True
                foreign = re.search(r"FOREIGN\s+KEY\s*\(([^)]*)\)", item, re.IGNORECASE)
                if foreign and reference:
                    table.foreign_keys.append(ForeignKey(_names(foreign.group(1)), reference.group(2),
                                                         _names(reference.group(3) or "")))
                unique = re.search(r"UNIQUE\s*\(([^)]*)\)", item, re.IGNORECASE)
                if unique:
                    table.indexes.append(("(unique)", _names(unique.group(1))))
                continue
            name = re.sub(r'[`"\[\]]', "", words[0])
            kind = words[1] if len(words) > 1 and words[1].upper() not in ("NOT", "NULL", "PRIMARY", "REFERENCES",
                                                                             "DEFAULT", "UNIQUE") else ""
            column = Column(name, kind, bool(re.search(r"PRIMARY\s+KEY", item, re.IGNORECASE)),
                            bool(re.search(r"NOT\s+NULL", item, re.IGNORECASE)))
            table.columns.append(column)
            if reference:
                table.foreign_keys.append(ForeignKey([name], reference.group(2), _names(reference.group(3) or "")))
        pk = [c.name for c in table.columns if c.pk]
        if pk:
            table.indexes.append(("(primary key)", pk))
        tables[table.name.lower()] = table
    for match in re.finditer(r"ALTER\s+TABLE\s+(?:ONLY\s+)?(?:" + IDENT + r"\.)?" + IDENT + r"[^;]*?FOREIGN\s+KEY\s*"
                             r"\(([^)]*)\)\s*REFERENCES\s+(?:" + IDENT + r"\.)?" + IDENT + r"\s*(?:\(([^)]*)\))?",
                             text, re.IGNORECASE):
        table = tables.get(match.group(2).lower())
        if table is not None:
            table.foreign_keys.append(ForeignKey(_names(match.group(3)), match.group(5), _names(match.group(6) or "")))
    for match in re.finditer(r"CREATE\s+(?:UNIQUE\s+)?INDEX\s+(?:CONCURRENTLY\s+)?(?:IF\s+NOT\s+EXISTS\s+)?" + IDENT
                             + r"\s+ON\s+(?:" + IDENT + r"\.)?" + IDENT + r"\s*(?:USING\s+\w+\s*)?\(([^)]*)\)",
                             text, re.IGNORECASE):
        table = tables.get(match.group(3).lower())
        if table is not None:
            table.indexes.append((match.group(1), _names(match.group(4))))
    return list(tables.values())


PRISMA_MODEL = re.compile(r"^model\s+(\w+)\s*\{(.*?)^\}", re.MULTILINE | re.DOTALL)
PRISMA_SCALARS = {"String", "Int", "BigInt", "Float", "Decimal", "Boolean", "DateTime", "Json", "Bytes"}


def prisma_schema(text: str) -> list[Table]:
    tables = []
    for match in PRISMA_MODEL.finditer(text):
        table = Table(match.group(1))
        for line in match.group(2).splitlines():
            words = line.split("//")[0].split()
            if len(words) < 2 or words[0].startswith("@@"):
                continue
            name, kind = words[0], words[1]
            relation = re.search(r"@relation\([^)]*fields:\s*\[([^\]]*)\][^)]*references:\s*\[([^\]]*)\]", line)
            if relation:
                table.foreign_keys.append(ForeignKey(_names(relation.group(1)), kind.rstrip("?[]"),
                                                     _names(relation.group(2))))
                continue
            if kind.rstrip("?[]") not in PRISMA_SCALARS:
                continue                                  # the other side of a relation: not a column
            table.columns.append(Column(name, kind.rstrip("?"), "@id" in line, not kind.endswith("?")))
        tables.append(table)
    return tables


def _mermaid_name(name: str) -> str:
    return re.sub(r"\W", "_", name) or "_"


def mermaid_er(tables: list[Table], max_columns: int = 25) -> str:
    """A Mermaid erDiagram: the tables with their columns (PK / FK marked) and one line per foreign key."""
    lines = ["erDiagram"]
    known = {t.name.lower() for t in tables}
    for table in tables:
        foreign = {column.lower() for key in table.foreign_keys for column in key.columns}
        lines.append(f"    {_mermaid_name(table.name)} {{")
        for column in table.columns[:max_columns]:
            marks = ",".join(mark for mark, on in (("PK", column.pk), ("FK", column.name.lower() in foreign)) if on)
            kind = _mermaid_name(column.type.split("(")[0]) if column.type else "value"
            lines.append(f"        {kind} {_mermaid_name(column.name)}" + (f" {marks}" if marks else ""))
        lines.append("    }")
    for table in tables:
        for key in table.foreign_keys:
            if key.table.lower() not in known:
                continue
            label = ", ".join(key.columns) or "ref"
            lines.append(f'    {_mermaid_name(key.table)} ||--o{{ {_mermaid_name(table.name)} : "{label}"')
    return "\n".join(lines)


def schema_text(tables: list[Table]) -> str:
    out = []
    for table in tables:
        columns = ", ".join(f"{c.name}{' ' + c.type if c.type else ''}{' PK' if c.pk else ''}" for c in table.columns)
        out.append(f"{table.name}({columns})")
        for key in table.foreign_keys:
            out.append(f"  FK ({', '.join(key.columns)}) -> {key.table}({', '.join(key.references)})")
        for name, columns_ in table.indexes:
            out.append(f"  index {name} ({', '.join(columns_)})")
    return "\n".join(out)


# --------------------------------------------------------------------------- #
# Plans and index advice (SQLite)
# --------------------------------------------------------------------------- #

def explain_sqlite(path: Path, sql: str, timeout_s: float = 30.0) -> list[str]:
    from engine.formats.sqlite.reader import run_query

    result = run_query(path, "EXPLAIN QUERY PLAN " + sql.strip().rstrip(";"), max_rows=500, timeout_s=timeout_s)
    return [str(row[-1]) for row in result.rows]


SCAN = re.compile(r"^SCAN (?:TABLE )?([\w$]+)(?: AS (\w+))?(?! USING)", re.IGNORECASE)
PREDICATE = re.compile(r"(?:\b([\w$]+)\.)?\b([\w$]+)\s*(?:=|<>|!=|<=|>=|<|>|\bIN\b|\bLIKE\b|\bBETWEEN\b|\bIS\b)",
                       re.IGNORECASE)


def _predicate_columns(sql: str) -> list[tuple[str, str]]:
    """(qualifier, column) of the WHERE / JOIN ON / ORDER BY / GROUP BY parts of a statement."""
    found = []
    for part in re.split(r"\b(?:WHERE|ON|AND|OR|HAVING)\b", sql, flags=re.IGNORECASE)[1:]:
        found += [(q or "", c) for q, c in PREDICATE.findall(part)]
    for clause in re.findall(r"\b(?:ORDER|GROUP)\s+BY\s+(.+?)(?:\bLIMIT\b|\bHAVING\b|$)", sql,
                             re.IGNORECASE | re.DOTALL):
        found += [(q or "", c) for q, c in re.findall(r"(?:\b([\w$]+)\.)?\b([\w$]+)", clause)
                  if c.upper() not in ("ASC", "DESC", "NULLS", "FIRST", "LAST")]
    return found


def _aliases(sql: str) -> dict[str, str]:
    aliases = {}
    for table, alias in re.findall(r"\b(?:FROM|JOIN)\s+([\w$]+)(?:\s+(?:AS\s+)?([\w$]+))?", sql, re.IGNORECASE):
        aliases[table.lower()] = table
        if alias and alias.upper() not in ("WHERE", "JOIN", "ON", "LEFT", "RIGHT", "INNER", "OUTER", "CROSS", "GROUP",
                                           "ORDER", "LIMIT", "NATURAL", "USING"):
            aliases[alias.lower()] = table
    return aliases


def index_candidates(sql: str, plan: list[str], tables: list[Table]) -> list[tuple[str, str]]:
    """(table, column) pairs worth an index: a table scanned in full whose filtered / joined column has no index
    starting with it."""
    by_name = {t.name.lower(): t for t in tables}
    aliases = _aliases(sql)
    scanned = {}
    for line in plan:
        match = SCAN.match(line.strip())
        if match and "USING" not in line.upper():
            # recent SQLite versions print the alias ("SCAN o"), older ones the table ("SCAN TABLE orders AS o")
            scanned[aliases.get(match.group(1).lower(), match.group(1)).lower()] = match.group(2)
    result: list[tuple[str, str]] = []
    for qualifier, column in _predicate_columns(sql):
        table_name = aliases.get(qualifier.lower(), qualifier) if qualifier else ""
        targets = [table_name.lower()] if table_name else list(scanned)
        for name in targets:
            table = by_name.get(name)
            if name not in scanned or table is None or table.column(column) is None:
                continue
            if any(columns and columns[0].lower() == column.lower() for _, columns in table.indexes):
                continue
            pair = (table.name, table.column(column).name)
            if pair not in result:
                result.append(pair)
    return result


def index_advice(path: Path, sql: str, work_dir: Path, timeout_s: float = 30.0) -> str:
    """The plan, the suggested indexes and, for each, the plan on a COPY of the database with that index."""
    from engine.formats.sqlite.guard import open_for_writing, quote_identifier, run_guarded
    from engine.formats.sqlite.writer import copy_database

    plan = explain_sqlite(path, sql, timeout_s)
    tables = sqlite_schema(path, timeout_s)
    lines = ["Plan (EXPLAIN QUERY PLAN):", *[f"  {line}" for line in plan]]
    candidates = index_candidates(sql, plan, tables)
    if not candidates:
        lines.append("No index to add: no full table scan on a filtered / joined / sorted column without an index.")
        return "\n".join(lines)
    statements = [f"CREATE INDEX idx_{_mermaid_name(t)}_{_mermaid_name(c)} ON {quote_identifier(t)}"
                  f"({quote_identifier(c)});" for t, c in candidates]
    lines.append("Suggested (not applied to the database):")
    lines += [f"  {statement}" for statement in statements]
    try:
        size = path.stat().st_size
    except OSError:
        size = MAX_VERIFY_BYTES + 1
    if size > MAX_VERIFY_BYTES:
        lines.append("Not verified: the database is too large to copy for the check.")
        return "\n".join(lines)
    work_dir.mkdir(parents=True, exist_ok=True)
    copy = work_dir / f"{path.stem}_index_check.sqlite"
    try:
        copy_database(path, copy, timeout_s)
        connection, deadline = open_for_writing(copy, timeout_s)
        try:
            for statement in statements:
                run_guarded(connection, deadline, statement)
            connection.commit()
        finally:
            connection.close()
        after = explain_sqlite(copy, sql, timeout_s)
    finally:
        for leftover in (copy, copy.with_name(copy.name + "-journal"), copy.with_name(copy.name + "-wal"),
                         copy.with_name(copy.name + "-shm")):
            leftover.unlink(missing_ok=True)              # CarlEgid's own temporary copy in the chat's scratch folder
    used = [line for line in after if "USING" in line.upper() and "INDEX IDX_" in line.upper()]
    lines.append("Verified on a copy: the plan " + ("USES the new index:" if used else "does NOT use it (keep the "
                                                                                       "table as it is):"))
    lines += [f"  {line}" for line in after]
    return "\n".join(lines)


# --------------------------------------------------------------------------- #
# Static safety review
# --------------------------------------------------------------------------- #

def _statements(text: str) -> list[str]:
    text = re.sub(r"--[^\n]*|/\*.*?\*/", "", text, flags=re.DOTALL)
    return [part.strip() for part in re.split(r";\s*(?:\n|$)", text) if part.strip()]


REVIEW_RULES: tuple[tuple[str, str, str], ...] = (
    ("danger", r"^\s*DROP\s+(TABLE|DATABASE|SCHEMA|VIEW|INDEX)\b", "drops an object: data / structure lost"),
    ("danger", r"^\s*TRUNCATE\b", "TRUNCATE empties the table"),
    ("danger", r"^\s*DELETE\s+FROM\s+[\w.\"`\[\]]+\s*$", "DELETE without WHERE: every row"),
    ("danger", r"^\s*UPDATE\s+[\w.\"`\[\]]+\s+SET\s+(?:(?!\bWHERE\b).)*$", "UPDATE without WHERE: every row"),
    ("danger", r"\bALTER\s+TABLE\b.*\bDROP\s+(COLUMN\b|CONSTRAINT\b|\w)", "ALTER TABLE ... DROP: data / constraint lost"),
    ("warning", r"^\s*(GRANT|REVOKE)\b", "changes permissions"),
    ("warning", r"\bSELECT\s+\*", "SELECT *: breaks when columns change; name the columns"),
    ("warning", r"\bNOT\s+IN\s*\(\s*SELECT\b", "NOT IN (SELECT ...) is empty when the subquery returns a NULL: "
                                               "use NOT EXISTS"),
    ("warning", r"\bLIKE\s+'%", "LIKE '%...' cannot use an index"),
    ("warning", r"\bORDER\s+BY\s+RAND(OM)?\(\)", "ORDER BY random() sorts the whole table"),
)


def review_sql(text: str) -> list[tuple[str, int, str, str]]:
    """(severity, statement number, rule message, statement start) for every finding."""
    statements = _statements(text)
    findings = []
    for number, statement in enumerate(statements, 1):
        flat = " ".join(statement.split())
        for severity, pattern, message in REVIEW_RULES:
            if re.search(pattern, flat, re.IGNORECASE | re.DOTALL):
                findings.append((severity, number, message, flat[:120]))
    writes = [s for s in statements if re.match(r"\s*(INSERT|UPDATE|DELETE|ALTER|CREATE|DROP)\b", s, re.IGNORECASE)]
    if len(writes) > 1 and not any(re.match(r"\s*(BEGIN|START\s+TRANSACTION)\b", s, re.IGNORECASE)
                                   for s in statements):
        findings.append(("warning", 0, f"{len(writes)} changes without BEGIN / COMMIT: a failure leaves the database "
                                       "half migrated", ""))
    return findings


# --------------------------------------------------------------------------- #
# DuckDB (agent side)
# --------------------------------------------------------------------------- #

# argv: <database or data file> <action: schema | query | explain> <sql or ""> <max rows>
DUCKDB_SCRIPT = r"""
import json, sys
import duckdb

import os
source, action, sql, limit = sys.argv[1], sys.argv[2], sys.argv[3], int(sys.argv[4])
memory_bytes = int(sys.argv[5]) if len(sys.argv) > 5 else 0
lower = source.lower()
if lower.endswith((".duckdb", ".ddb", ".db")):
    con = duckdb.connect(source, read_only=True)
    con.execute("SET enable_external_access = false")    # no other file read or written by the query
else:
    con = duckdb.connect(":memory:")
    reader = "read_parquet" if lower.endswith(".parquet") else "read_json_auto" if lower.endswith(
        (".json", ".jsonl", ".ndjson")) else "read_csv_auto"
    quoted = "'" + source.replace("'", "''") + "'"
    if os.path.getsize(source) <= memory_bytes:
        # small enough: the data is loaded into memory, then no file at all can be read or written by the query
        con.execute(f"CREATE TABLE data AS SELECT * FROM {reader}({quoted})")
        con.execute("SET enable_external_access = false")
    else:
        # larger: read in place, with file access limited to this one file (DuckDB 1.3+); older DuckDB: refused
        try:
            con.execute(f"SET allowed_paths = [{quoted}]")
        except Exception:
            print("REFUSED: this DuckDB cannot limit file access to one file (1.3 or later is needed); the file is "
                  "larger than langpacks.duckdb_memory_mb", file=sys.stderr)
            sys.exit(3)
        con.execute("SET enable_external_access = false")
        con.execute(f"CREATE VIEW data AS SELECT * FROM {reader}({quoted})")
if action == "schema":
    rows = con.execute("SELECT table_name, column_name, data_type FROM information_schema.columns "
                       "ORDER BY table_name, ordinal_position").fetchall()
    print(json.dumps({"columns": ["table", "column", "type"], "rows": rows}, default=str))
else:
    text = ("EXPLAIN " + sql) if action == "explain" else sql
    cursor = con.execute(text)
    names = [d[0] for d in cursor.description or []]
    rows = cursor.fetchmany(limit + 1)
    print(json.dumps({"columns": names, "rows": rows[:limit], "more": len(rows) > limit}, default=str))
"""
# ONE read-only statement: DuckDB's execute() runs every statement of the text, so "SELECT 1; COPY data TO '...'"
# must not pass on the strength of its first word. The text is tokenized (quoted strings, quoted identifiers, -- and
# /* */ comments): a ";" counts only in code, and a quote inside a comment never opens a string ("SELECT 1 /* ' */;
# COPY ... '" is two statements for DuckDB). Forms whose extent another parser could read differently are refused:
# E'...' strings (backslash escapes), $$ / $tag$ dollar quoting, nested /* comments, unterminated strings / comments.
READ_ONLY_START = re.compile(r"^\s*(SELECT|WITH|EXPLAIN|DESCRIBE|SHOW|SUMMARIZE|PRAGMA\s+(table_info|show_tables))\b",
                             re.IGNORECASE)


def _sql_code(sql: str) -> str | None:
    """The statement text with comments removed and string / identifier contents blanked; None when ambiguous."""
    out: list[str] = []
    i, n = 0, len(sql)
    while i < n:
        char = sql[i]
        if sql.startswith("--", i):
            end = sql.find("\n", i)
            i = n if end < 0 else end
            out.append(" ")
        elif sql.startswith("/*", i):
            end = sql.find("*/", i + 2)
            if end < 0 or "/*" in sql[i + 2:end]:
                return None                               # unterminated or nested block comment
            i = end + 2
            out.append(" ")
        elif char in "'\"":
            if char == "'" and i > 0 and sql[i - 1] in "eE" and (i < 2 or not (sql[i - 2].isalnum() or sql[i - 2] == "_")):
                return None                               # E'...' escape string: backslashes change its extent
            j = i + 1
            while True:
                j = sql.find(char, j)
                if j < 0:
                    return None                           # unterminated string / identifier
                if sql.startswith(char * 2, j):           # doubled quote: still inside
                    j += 2
                    continue
                break
            out.append(f"{char}{char}")
            i = j + 1
        elif char == "$":
            return None                                   # dollar quoting ($$...$$, $tag$...$tag$)
        else:
            out.append(char)
            i += 1
    return "".join(out)


def is_read_only_sql(sql: str) -> bool:
    """One read-only statement (SELECT / WITH / EXPLAIN / DESCRIBE / SHOW / SUMMARIZE / two PRAGMAs), nothing after."""
    code = _sql_code(sql or "")
    if code is None:
        return False
    statement, _, rest = code.partition(";")
    # empty statements after it ("SELECT 1;;") are harmless; anything else is a second statement
    return bool(READ_ONLY_START.match(statement)) and not rest.replace(";", " ").strip()
