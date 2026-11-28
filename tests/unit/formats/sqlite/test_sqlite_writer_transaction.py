"""
engine/formats/sqlite/writer.py keeps an edit in ONE transaction (review 2026-10-29): the BEGIN; / COMMIT; wrapping
of a migration is skipped, a COMMIT / ROLLBACK / SAVEPOINT hidden behind a comment is refused, and a failed edit keeps
nothing (also not the statements before a smuggled COMMIT, nor a VACUUM INTO after it).
"""

from __future__ import annotations

import sqlite3

import pytest

from engine.formats.sqlite.guard import SqliteError
from engine.formats.sqlite.writer import apply_operations


@pytest.fixture
def db(tmp_path):
    path = tmp_path / "a.db"
    connection = sqlite3.connect(path)
    connection.execute("CREATE TABLE t(x)")
    connection.commit()
    connection.close()
    return path


def rows(path):
    connection = sqlite3.connect(path)
    try:
        return connection.execute("SELECT x FROM t ORDER BY x").fetchall()
    finally:
        connection.close()


def test_begin_commit_with_semicolons_are_the_edit_transaction(db):
    apply_operations(db, [{"op": "sql", "sql": "BEGIN;\nINSERT INTO t VALUES(1);\nCOMMIT;"}], None, 5)
    apply_operations(db, [{"op": "sql", "sql": "BEGIN TRANSACTION;\nINSERT INTO t VALUES(2);\nEND;"}], None, 5)
    assert rows(db) == [(1,), (2,)]


@pytest.mark.parametrize("sql", ["INSERT INTO t VALUES(3); COMMIT; INSERT INTO nope VALUES(4);",
                                 "INSERT INTO t VALUES(3); /**/ COMMIT; INSERT INTO nope VALUES(4);",
                                 "INSERT INTO t VALUES(3); /* x */ SAVEPOINT s; INSERT INTO nope VALUES(4);"])
def test_failed_edit_keeps_nothing(db, sql):
    with pytest.raises(SqliteError):
        apply_operations(db, [{"op": "sql", "sql": sql}], None, 5)
    assert rows(db) == []


def test_vacuum_into_after_a_smuggled_commit_writes_no_file(db, tmp_path):
    out = tmp_path / "out.db"
    with pytest.raises(SqliteError):
        apply_operations(db, [{"op": "sql", "sql": f"/**/ COMMIT; VACUUM /* ; */ INTO '{out}';"}], None, 5)
    assert not out.exists()
