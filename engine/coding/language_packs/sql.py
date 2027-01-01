"""
The SQL and databases language pack: projects whose content is mostly SQL scripts, migrations and database files
(dbt, Flyway, Liquibase, sqitch projects, schema repositories, a folder of .sqlite / .duckdb files).

Its tools: query_sqlite / edit_sqlite (the existing SQLite tools: read-only reader, writes on a COPY by default),
sql_database (engine/tools/code/language_packs.py: schema and ER diagram, EXPLAIN with index advice, DuckDB read-only,
statement safety review), create_diagram for the ER diagrams, lang_check (SQLFluff lint / parse) and solution_search.

SAFETY (the never-delete rule): queries are read-only by default; a write or DDL on a real database only on a copy or
after the user's explicit confirmation; never DROP / DELETE / TRUNCATE without the user's consent.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

from engine.coding.language_packs import SearchSpec
from engine.coding.language_packs.pack_kit import joined, make_pack, read_text

DATABASE_SUFFIXES = (".sqlite", ".sqlite3", ".db", ".duckdb", ".ddb")
MIGRATION_DIRS = ("migrations", "db/migrate", "db/migrations", "alembic/versions", "prisma/migrations",
                  "src/main/resources/db/migration", "sql/migrations", "database/migrations", "flyway/sql")


def _size(path: Path) -> str:
    try:
        size = path.stat().st_size
    except OSError:
        return "?"
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return "?"


def facts(root: Path) -> list[str]:
    from engine.coding.language_packs.toolchains import project_files, sql_dialect

    found = []
    databases = [path for path in sorted(root.iterdir()) if path.is_file() and path.suffix.lower() in DATABASE_SUFFIXES] \
        if root.is_dir() else []
    databases += [root / rel for rel in project_files(root, DATABASE_SUFFIXES, 20) if os.sep in rel]
    if databases:
        found.append("database files: " + joined([f"{path.relative_to(root)} ({_size(path)})" for path in databases], 6)
                     + ".")
    scripts = project_files(root, (".sql",))
    migrations = [folder for folder in MIGRATION_DIRS if (root / folder).is_dir()]
    flyway = [rel for rel in scripts if re.match(r"V\d+(_\d+)*__", Path(rel).name)]
    parts = [f"{len(scripts)} .sql scripts", f"dialect {sql_dialect(root)}"]
    if migrations:
        parts.append(f"migrations in {joined(migrations)}")
    if flyway:
        parts.append(f"{len(flyway)} Flyway versioned scripts")
    if (root / "dbt_project.yml").exists():
        text = read_text(root / "dbt_project.yml")
        match = re.search(r"^name:\s*['\"]?([\w-]+)", text, re.MULTILINE)
        parts.append(f"dbt project {match.group(1) if match else ''}".strip())
    prisma = [rel for rel in project_files(root, (".prisma",), 5)]
    if prisma:
        parts.append(f"Prisma schema {prisma[0]}")
    for name, label in (("liquibase.properties", "Liquibase"), ("sqitch.plan", "sqitch"), ("alembic.ini", "Alembic")):
        if (root / name).exists():
            parts.append(label)
    found.append("; ".join(parts) + ".")
    return found


RULES = (
    "Databases are READ-ONLY by default (query_sqlite, sql_database). Writes / DDL only on a copy (edit_sqlite) or "
    "after the user's explicit confirmation; never DROP / DELETE / TRUNCATE a real table without the user's consent.",
    "Parameterised queries only (no SQL built from strings: injection); check plans with EXPLAIN before adding an "
    "index; schema changes as reviewed migration files, with the matching rollback.",
)

SEARCH = SearchSpec("sql", "sql", ("postgresql.org", "sqlite.org", "dev.mysql.com", "duckdb.org"))

PACK = make_pack("sql", "SQL / databases", facts, RULES,
                 extra_tools=("sql_database", "query_sqlite", "edit_sqlite", "create_diagram"), search=SEARCH)
