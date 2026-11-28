"""
T41: SQLite databases made by the real `sqlite3` program, read by CarlEgid (engine/formats/sqlite, query_sqlite):

  - a database written by the CLI in WAL mode: unicode table and values, NULLs, int64 extremes, 1e308, emoji, blobs,
    a STRICT WITHOUT ROWID table, generated columns, a foreign key, a partial unique index, a view, a trigger and a
    50,000-row table: described and queried exactly, fast, and every write refused with the file byte-identical;
  - the same database while the CLI holds it open with a write transaction: committed rows seen, the rest not;
  - damaged copies (truncated, a random schema page, a wrong page size): a readable SqliteError, never a crash;
  - CarlEgid's edited copy (edit_sqlite's writer) passes the CLI's own integrity check and reads back in the CLI;
  - query_sqlite end to end: the structured rows keep int64 and unicode values.

Skipped with the reason when the sqlite3 program is not installed.
"""

from __future__ import annotations

import asyncio
import hashlib
import shutil
import subprocess
import time
from pathlib import Path

import pytest

from engine.formats.sqlite.guard import SqliteError
from engine.formats.sqlite.reader import describe_info, inspect_database, run_query, short_description

SQLITE3 = shutil.which("sqlite3")
pytestmark = pytest.mark.skipif(SQLITE3 is None, reason="the sqlite3 program is not installed (sqlite3 package)")
BIG_ROWS = 50_000
SCRIPT = f"""
PRAGMA journal_mode = wal;
PRAGMA application_id = 1196446541;
CREATE TABLE città (id INTEGER PRIMARY KEY, nome TEXT NOT NULL, abitanti INTEGER, area REAL, foto BLOB);
INSERT INTO città VALUES (1, 'Roma', 2749031, 1287.36, x'89504e47'), (2, 'Forlì', NULL, 228.2, NULL),
  (3, '東京', 13960000, NULL, NULL), (4, 'naïve "quoted" ; name', 0, -0.5, zeroblob(10));
CREATE TABLE typed (k TEXT PRIMARY KEY, i INTEGER, r REAL, t TEXT, b BLOB) STRICT, WITHOUT ROWID;
INSERT INTO typed VALUES ('a', 9223372036854775807, 1e308, 'emoji 😀', x''),
  ('b', -9223372036854775808, 0.1, '', NULL), ('c', NULL, NULL, NULL, NULL);
CREATE TABLE gen (a INTEGER, b INTEGER GENERATED ALWAYS AS (a * 2) VIRTUAL, c TEXT AS (upper('x' || a)) STORED);
INSERT INTO gen(a) VALUES (1), (2), (NULL);
CREATE TABLE big (id INTEGER PRIMARY KEY, bucket INTEGER, label TEXT, value REAL);
WITH RECURSIVE n(x) AS (SELECT 1 UNION ALL SELECT x + 1 FROM n WHERE x < {BIG_ROWS})
INSERT INTO big SELECT x, x % 97, 'row ' || x, x * 0.25 FROM n;
CREATE INDEX big_bucket ON big(bucket, label);
CREATE UNIQUE INDEX big_label_partial ON big(label) WHERE bucket = 0;
CREATE TABLE child (id INTEGER PRIMARY KEY, city INTEGER REFERENCES città(id) ON DELETE CASCADE, note TEXT);
INSERT INTO child VALUES (1, 1, 'ok'), (2, 2, NULL);
CREATE VIEW bucket_totals AS SELECT bucket, count(*) AS n, sum(value) AS total FROM big GROUP BY bucket;
CREATE TRIGGER child_touch AFTER INSERT ON child BEGIN SELECT 1; END;
"""


def cli(database: Path, sql: str) -> str:
    done = subprocess.run([SQLITE3, str(database)], input=sql, capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stderr
    return done.stdout


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.fixture(scope="module")
def made_by_cli(tmp_path_factory) -> Path:
    database = tmp_path_factory.mktemp("sqlite_cli") / "made_by_cli.db"
    cli(database, SCRIPT)
    return database


def test_the_description_of_a_cli_database_is_complete_and_fast(made_by_cli):
    started = time.perf_counter()
    info = inspect_database(made_by_cli)
    assert time.perf_counter() - started < 5
    assert info.table_counts() == {"big": BIG_ROWS, "child": 2, "città": 4, "gen": 3, "typed": 3}
    text = describe_info(info)
    assert "journal wal" in text and "application_id 1196446541" in text
    assert "typed (STRICT, WITHOUT ROWID): 3 rows" in text
    assert "b INTEGER GENERATED" in text and "c TEXT GENERATED" in text
    assert "(city) -> città(id) ON DELETE CASCADE" in text
    assert "big_label_partial (label) unique partial" in text and "big_bucket (bucket, label)" in text
    assert "bucket_totals: CREATE VIEW" in text and "child_touch on child" in text
    assert "東京" in text and "<blob 4 bytes>" in text and "NULL" in text
    assert short_description(made_by_cli).endswith("typed (3 rows); 1 view")


def test_queries_return_the_exact_values_the_cli_stored(made_by_cli):
    rows = run_query(made_by_cli, "SELECT k, i, r, t, b FROM typed ORDER BY k").rows
    assert rows == [("a", 9223372036854775807, 1e308, "emoji 😀", b""), ("b", -9223372036854775808, 0.1, "", None),
                    ("c", None, None, None, None)]
    assert run_query(made_by_cli, "SELECT a, b, c FROM gen ORDER BY rowid").rows == [(1, 2, "X1"), (2, 4, "X2"),
                                                                                       (None, None, None)]
    assert run_query(made_by_cli, 'SELECT id FROM "città" WHERE nome = ?', ["東京"]).rows == [(3,)]
    started = time.perf_counter()
    total = run_query(made_by_cli, "SELECT sum(n), sum(total) FROM bucket_totals").rows
    assert total == [(BIG_ROWS, sum(x * 0.25 for x in range(1, BIG_ROWS + 1)))]
    assert time.perf_counter() - started < 5
    shown = run_query(made_by_cli, "SELECT id FROM big", max_rows=10)
    assert len(shown.rows) == 10 and shown.more
    assert cli(made_by_cli, "SELECT count(*) FROM big;").strip() == str(BIG_ROWS)


@pytest.mark.parametrize("sql", ["INSERT INTO child VALUES (9, 1, 'x')", "DELETE FROM big", "DROP VIEW bucket_totals",
                                 "PRAGMA journal_mode = delete", "VACUUM", "ATTACH 'other.db' AS other"])
def test_every_write_is_refused_and_the_file_is_unchanged(made_by_cli, sql):
    before = digest(made_by_cli)
    with pytest.raises(SqliteError):
        run_query(made_by_cli, sql)
    assert digest(made_by_cli) == before


def test_a_database_the_cli_holds_open_shows_only_committed_rows(made_by_cli, tmp_path):
    database = tmp_path / "open.db"
    shutil.copyfile(made_by_cli, database)
    process = subprocess.Popen([SQLITE3, str(database)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                               stderr=subprocess.PIPE, text=True)
    try:
        process.stdin.write("INSERT INTO child VALUES (10, 1, 'committed');\nBEGIN IMMEDIATE;\n"
                            "INSERT INTO child VALUES (11, 1, 'pending');\nSELECT 'ready';\n")
        process.stdin.flush()
        assert process.stdout.readline().strip() == "ready"
        assert run_query(database, "SELECT id FROM child ORDER BY id").rows == [(1,), (2,), (10,)]
        assert inspect_database(database, sample_rows=0).table_counts()["child"] == 3
        process.stdin.write("COMMIT;\n.quit\n")
        process.stdin.flush()
        process.wait(30)
    finally:
        if process.poll() is None:
            process.kill()
    assert run_query(database, "SELECT count(*) FROM child").rows == [(4,)]


def _damaged(source: bytes, kind: str) -> bytes:
    data = bytearray(source)
    if kind == "truncated":
        return bytes(data[:len(data) // 2])
    if kind == "header only":
        return bytes(data[:100])
    if kind == "schema page":
        data[100:4096] = bytes((i * 37 + 11) % 256 for i in range(3996))
    elif kind == "page size":
        data[16:18] = b"\x00\x03"
    return bytes(data)


@pytest.mark.parametrize("kind", ["truncated", "header only", "schema page", "page size"])
def test_a_damaged_copy_is_a_readable_error(made_by_cli, tmp_path, kind):
    database = tmp_path / "damaged.db"
    shutil.copyfile(made_by_cli, database)
    cli(database, "PRAGMA wal_checkpoint(TRUNCATE);")
    database.write_bytes(_damaged(database.read_bytes(), kind))
    for read in (lambda: inspect_database(database), lambda: short_description(database),
                 lambda: run_query(database, "SELECT sum(value) FROM big")):
        with pytest.raises(SqliteError):
            read()


def test_the_cli_accepts_carlegids_edited_copy(made_by_cli, tmp_path):
    from engine.formats.sqlite.writer import apply_operations, copy_database

    target = tmp_path / "edited.db"
    copy_database(made_by_cli, target, 30)
    result = apply_operations(target, [{"op": "sql", "sql": "INSERT INTO child VALUES (5, 3, 'nuova città ✓'); "
                                                            "UPDATE big SET label = upper(label) WHERE bucket = 1;"}],
                              Path, 30)
    assert result.changes == 1 + len([x for x in range(1, BIG_ROWS + 1) if x % 97 == 1])
    assert cli(target, "PRAGMA integrity_check;").strip() == "ok"
    assert cli(target, "PRAGMA foreign_key_check;").strip() == ""
    assert cli(target, "SELECT note FROM child WHERE id = 5;").strip() == "nuova città ✓"
    assert cli(target, "SELECT label FROM big WHERE id = 1;").strip() == "ROW 1"
    assert run_query(made_by_cli, "SELECT count(*) FROM child").rows == [(2,)]          # the original untouched


def test_query_sqlite_tool_keeps_int64_and_unicode_in_its_structured_rows(services, made_by_cli):
    from engine.tools.files.sqlite import QuerySqliteTool
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        return None

    context = ToolContext(conversation_id="realfile-sqlite", model_name="m", services=services, emit=emit)
    tool = QuerySqliteTool()
    result = asyncio.run(tool.run({"path": str(made_by_cli), "sql": "SELECT k, i, t FROM typed ORDER BY k"},
                                  context))
    assert result.ok, result.output
    assert result.structured["rows"][0] == ["a", 9223372036854775807, "emoji 😀"]
    described = asyncio.run(tool.run({"path": str(made_by_cli)}, context))
    assert {t["name"]: t["rows"] for t in described.structured["tables"]}["città"] == 4
