"""
SQLite databases: inspection, read-only queries and writes on a copy (engine/tools/files/sqlite.py).

  guard.py    connections opened for untrusted files: read-only (URI mode=ro), an authorizer that refuses every
              write / ATTACH / load_extension, defensive mode, trusted_schema off, no attached databases, a time limit
              (progress handler) and bounded rows / cell sizes
  reader.py   the description (tables, columns, row counts, indexes, foreign keys, views, triggers, sample rows)
              and read-only queries
  writer.py   SQL statements, migration files, CSV / Parquet imports applied in ONE transaction to a copy in the
              chat's outputs folder (or, when the user named the database, in place after a backup copy)

The file is recognised from its 16-byte header ("SQLite format 3\\0"), whatever the extension (.sqlite, .db,
.gpkg, .mbtiles, places.sqlite ...).
"""

from __future__ import annotations

from pathlib import Path

SQLITE_HEADER = b"SQLite format 3\x00"
SQLITE_SUFFIXES = (".sqlite", ".sqlite3", ".db", ".db3", ".s3db", ".sl3")


def is_sqlite_file(path: Path | str) -> bool:
    try:
        with open(path, "rb") as handle:
            return handle.read(16) == SQLITE_HEADER
    except OSError:
        return False
