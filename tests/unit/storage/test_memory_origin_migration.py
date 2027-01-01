"""
SR26-31: main migration step 40, memories.origin + memory_versions.origin (engine/storage/main_migrations_more.py).

  - a database of version 39 (or 38: step 39, sessions.verified_at, then 40) with memories and their history reaches
    40: every memory "unknown", the versions NULL, nothing else of the rows changed
  - the step is idempotent (run again on the migrated database: no change, no error)
  - what the previous release writes still works on the migrated database: its INSERTs name no origin, so its new
    memories are "unknown" and its versions NULL; a database of version 40 is opened by it as it is
"""

from __future__ import annotations

import sqlite3

import pytest

from engine.storage import database as database_module
from engine.storage.database import Database
from engine.storage.main_migrations_more import memory_origin
from engine.storage.migrations import user_version

OLD_MEMORY_INSERT = ("INSERT INTO memories (id, name, type, description, content, embedding, source_conversation_id, "
                     "user_id, created_at, updated_at, why, scope, review_at, confirmed) "
                     "VALUES (?, ?, 'user', ?, ?, NULL, NULL, ?, 'x', 'x', NULL, 'user', NULL, 1)")
OLD_VERSION_INSERT = ("INSERT INTO memory_versions (memory_id, version, user_id, action, actor, detail, name, type, "
                      "description, content, why, scope, review_at, confirmed, source_conversation_id, created_at) "
                      "VALUES (?, 1, ?, 'created', 'user', NULL, ?, 'user', 'd', 'c', NULL, 'user', NULL, 1, NULL, 'x')")


def _rows(connection, sql):
    return [tuple(row) for row in connection.execute(sql).fetchall()]


@pytest.mark.parametrize("start", [38, 39])
def test_an_older_database_reaches_40_with_every_memory_unknown(tmp_path, monkeypatch, start):
    path = tmp_path / "main.sqlite3"
    steps = database_module.MAIN_STEPS
    assert steps[39].version == 40 and steps[39].apply is memory_origin
    monkeypatch.setattr(database_module, "MAIN_STEPS", steps[:start])
    old = Database(path)
    assert user_version(old._connection) == start
    with old.transaction() as conn:
        conn.execute(OLD_MEMORY_INSERT, ("m1", "home", "Lives in Turin", "The user lives in Turin.", None))
        conn.execute(OLD_MEMORY_INSERT, ("m2", "cello", "Plays the cello", "The user plays the cello.", "bob"))
        conn.execute(OLD_VERSION_INSERT, ("m1", None, "home"))
    before = _rows(old._connection, "SELECT id, name, description, content, user_id, confirmed FROM memories ORDER BY id")
    old.close()

    monkeypatch.setattr(database_module, "MAIN_STEPS", steps)
    database = Database(path)
    try:
        connection = database._connection
        assert user_version(connection) == len(steps) >= 40
        assert "verified_at" in {row[1] for row in connection.execute("PRAGMA table_info(sessions)")}   # step 39 too
        assert _rows(connection, "SELECT id, name, description, content, user_id, confirmed FROM memories "
                                 "ORDER BY id") == before
        assert _rows(connection, "SELECT id, origin FROM memories ORDER BY id") == [("m1", "unknown"), ("m2", "unknown")]
        assert _rows(connection, "SELECT memory_id, origin FROM memory_versions") == [("m1", None)]
        schema = sorted(_rows(connection, "SELECT name, type FROM pragma_table_info('memories')"))
        connection.commit()
        connection.execute("BEGIN IMMEDIATE")
        memory_origin(connection)                                   # idempotent: nothing to add a second time
        connection.commit()
        assert sorted(_rows(connection, "SELECT name, type FROM pragma_table_info('memories')")) == schema
        # the previous release's writes: no origin named
        connection.execute(OLD_MEMORY_INSERT, ("m3", "boat", "Has a boat", "The user has a boat.", None))
        connection.execute(OLD_VERSION_INSERT, ("m3", None, "boat"))
        connection.commit()
        assert _rows(connection, "SELECT origin FROM memories WHERE id = 'm3'") == [("unknown",)]
        assert _rows(connection, "SELECT origin FROM memory_versions WHERE memory_id = 'm3'") == [(None,)]
    finally:
        database.close()

    monkeypatch.setattr(database_module, "MAIN_STEPS", steps[:39])     # the previous release opens it as it is
    previous = Database(path)
    try:
        assert user_version(previous._connection) == len(steps)
        assert len(previous.query("SELECT id, name, type, description, content FROM memories")) == 3
    finally:
        previous.close()


def test_a_version_39_database_that_already_has_the_column_is_adopted(tmp_path, monkeypatch):
    """Step 40 on a v39 file whose memories already carry an origin (the column added earlier): no change, no loss."""
    path = tmp_path / "main.sqlite3"
    steps = database_module.MAIN_STEPS
    monkeypatch.setattr(database_module, "MAIN_STEPS", steps[:39])
    old = Database(path)
    with old.transaction() as conn:
        memory_origin(conn)
        conn.execute(OLD_MEMORY_INSERT, ("m1", "home", "Lives in Turin", "The user lives in Turin.", None))
        conn.execute("UPDATE memories SET origin = 'user' WHERE id = 'm1'")
    old.close()
    monkeypatch.setattr(database_module, "MAIN_STEPS", steps)
    database = Database(path)
    try:
        assert user_version(database._connection) == len(steps)
        assert _rows(database._connection, "SELECT id, origin FROM memories") == [("m1", "user")]
    finally:
        database.close()


def test_the_new_engine_reads_the_legacy_rows_as_unknown(tmp_path):
    from engine.memory.long_term_memory import LongTermMemory

    database = Database(tmp_path / "main.sqlite3")
    try:
        with database.transaction() as conn:
            conn.execute(OLD_MEMORY_INSERT, ("m1", "home", "Lives in Turin", "The user lives in Turin.", None))
        store = LongTermMemory(database, None, "embed")
        assert store.get("m1")["origin"] == "unknown"
        assert store.list_all(None)[0]["origin"] == "unknown"
        assert "- [user] home - Lives in Turin" == store.index_text(None)
    finally:
        database.close()


@pytest.mark.single_file_db
def test_a_raw_sqlite_reader_sees_the_column_with_its_default(tmp_path):
    path = tmp_path / "main.sqlite3"
    Database(path).close()
    with sqlite3.connect(path) as raw:
        columns = {row[1]: (row[2], row[4]) for row in raw.execute("PRAGMA table_info(memories)")}
    raw.close()
    assert columns["origin"] == ("TEXT", "'unknown'")
