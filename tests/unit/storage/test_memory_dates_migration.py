"""
EV-4: main migration step 41, memories / memory_versions .as_of + .valid_until (engine/storage/main_migrations_more.py).

  - a database of version 40 with memories and their history reaches 41: every memory and version undated (NULL =
    unknown), nothing else of the rows changed
  - the step is idempotent (run again on the migrated database: no change, no error)
  - what the previous release (0746) writes still works on the migrated database: its INSERTs name neither column, so
    its new memories and versions are undated; a database of version 41 is opened by it as it is
  - the new engine reads a legacy memory as unknown: no "as of", no limit, the index and the label as before
"""

from __future__ import annotations

import asyncio

from engine.storage import database as database_module
from engine.storage.database import Database
from engine.storage.main_migrations_more import memory_dates
from engine.storage.migrations import user_version

OLD_MEMORY_INSERT = ("INSERT INTO memories (id, name, type, description, content, embedding, source_conversation_id, "
                     "user_id, created_at, updated_at, why, scope, review_at, confirmed, origin) "
                     "VALUES (?, ?, 'user', ?, ?, NULL, NULL, ?, '2026-05-02T10:00:00', '2026-05-02T10:00:00', NULL, "
                     "'user', NULL, 1, 'user')")
OLD_VERSION_INSERT = ("INSERT INTO memory_versions (memory_id, version, user_id, action, actor, detail, name, type, "
                      "description, content, why, scope, review_at, confirmed, source_conversation_id, origin, "
                      "created_at) VALUES (?, 1, ?, 'created', 'user', NULL, ?, 'user', 'd', 'c', NULL, 'user', NULL, 1, "
                      "NULL, 'user', '2026-05-02T10:00:00')")


def _rows(connection, sql):
    return [tuple(row) for row in connection.execute(sql).fetchall()]


def _columns(connection, table):
    return sorted(_rows(connection, f"SELECT name, type FROM pragma_table_info('{table}')"))


def test_a_version_40_database_reaches_41_with_every_memory_undated(tmp_path, monkeypatch):
    path = tmp_path / "main.sqlite3"
    steps = database_module.MAIN_STEPS
    assert steps[40].version == 41 and steps[40].apply is memory_dates
    monkeypatch.setattr(database_module, "MAIN_STEPS", steps[:40])
    old = Database(path)
    assert user_version(old._connection) == 40
    with old.transaction() as conn:
        conn.execute(OLD_MEMORY_INSERT, ("m1", "home", "Lives in Turin", "The user lives in Turin.", None))
        conn.execute(OLD_MEMORY_INSERT, ("m2", "cello", "Plays the cello", "The user plays the cello.", "bob"))
        conn.execute(OLD_VERSION_INSERT, ("m1", None, "home"))
    before = _rows(old._connection, "SELECT * FROM memories ORDER BY id")
    old.close()

    monkeypatch.setattr(database_module, "MAIN_STEPS", steps)
    database = Database(path)
    try:
        connection = database._connection
        assert user_version(connection) == len(steps) >= 41               # later steps may follow
        assert _rows(connection, "SELECT id, name, type, description, content, embedding, source_conversation_id, "
                                 "user_id, created_at, updated_at, last_used_at, use_count, why, scope, review_at, "
                                 "confirmed, origin FROM memories ORDER BY id") == before
        assert _rows(connection, "SELECT id, as_of, valid_until FROM memories ORDER BY id") == [("m1", None, None),
                                                                                                ("m2", None, None)]
        assert _rows(connection, "SELECT memory_id, as_of, valid_until FROM memory_versions") == [("m1", None, None)]
        memories, versions = _columns(connection, "memories"), _columns(connection, "memory_versions")
        connection.commit()
        connection.execute("BEGIN IMMEDIATE")
        memory_dates(connection)                                    # idempotent: nothing to add a second time
        connection.commit()
        assert _columns(connection, "memories") == memories and _columns(connection, "memory_versions") == versions
        # the previous release's writes: neither column named
        connection.execute(OLD_MEMORY_INSERT, ("m3", "boat", "Has a boat", "The user has a boat.", None))
        connection.execute(OLD_VERSION_INSERT, ("m3", None, "boat"))
        connection.commit()
        assert _rows(connection, "SELECT as_of, valid_until FROM memories WHERE id = 'm3'") == [(None, None)]
        assert _rows(connection, "SELECT as_of, valid_until FROM memory_versions WHERE memory_id = 'm3'") == [(None, None)]
    finally:
        database.close()

    monkeypatch.setattr(database_module, "MAIN_STEPS", steps[:40])     # the previous release opens it as it is
    previous = Database(path)
    try:
        assert user_version(previous._connection) == len(steps)
        assert len(previous.query("SELECT id, name, type, description, content, origin FROM memories")) == 3
    finally:
        previous.close()


def test_the_new_engine_reads_a_legacy_memory_as_unknown_and_dates_it_at_its_next_statement(tmp_path):
    from engine.agents.prompts.prompts import memory_label
    from engine.memory.long_term_memory import LongTermMemory

    database = Database(tmp_path / "main.sqlite3")
    try:
        with database.transaction() as conn:
            conn.execute(OLD_MEMORY_INSERT, ("m1", "home", "Lives in Turin", "The user lives in Turin.", None))
        store = LongTermMemory(database, None, "embed")
        legacy = store.get("m1")
        assert legacy["as_of"] is None and legacy["valid_until"] is None
        assert store.index_text(None) == "- [user] home - Lives in Turin"
        assert memory_label(legacy) == "[memory, saved 2026-05-02]"                    # the label as before
        store.dated = True                                                             # the switch on: still as before
        assert store.index_text(None) == "- [user] home - Lives in Turin"
        changed = store.update("m1", content="The user lives in Milan until 30 June 2099.")
        assert changed["as_of"] and changed["valid_until"] == "2099-06-30"
        versions = store.history.versions("m1", None)
        # the state of before kept as the first ("earlier") version, undated as it was; the change dated
        assert [(v["action"], v["as_of"], v["valid_until"]) for v in versions] == [
            ("edited", changed["as_of"], "2099-06-30"), ("earlier", None, None)]
        restored = asyncio.run(store.restore("m1", 1, None))
        assert restored["content"] == "The user lives in Turin." and restored["as_of"] is None
        assert restored["valid_until"] is None
    finally:
        database.close()
