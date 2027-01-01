"""
AR-16: numbered store migrations (engine/storage/migrations.py; steps in main_migrations.py, knowledge_index.py
KNOWLEDGE_STEPS). Committed fixtures of three historical main-database shapes
(tests/fixtures/storage/*.sql: before accounts, before per-user memory names, before the message full-text index) reach
the current schema with the same rows, the same full-text hits and the constraints; a second open is a no-op; a crash
between steps resumes at the next open; a database from a newer engine is opened as it is; a fresh store's schema must
match the fingerprint recorded for its last version (tests/support/store_schema_versions.json), so a schema change
without a new step fails here.

    python tests/unit/storage/test_store_migrations.py --record     # after adding a step: record the new fingerprints
"""

from __future__ import annotations

import hashlib
import json
import logging
import sqlite3
import sys
from pathlib import Path

import pytest

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from engine.knowledge import knowledge_index
from engine.storage import database as database_module
from engine.storage.database import Database
from engine.storage.migrations import Step, check_steps, meta_version, schema_fingerprint, user_version

ROOT = Path(__file__).resolve().parents[3]
FIXTURES = ROOT / "tests" / "fixtures" / "storage"
RECORDED = ROOT / "tests" / "support" / "store_schema_versions.json"
SHAPES = ("main_pre_user_id", "main_pre_memory_names", "main_pre_fts")


def _old_database(path: Path, shape: str) -> Path:
    connection = sqlite3.connect(path)
    connection.executescript((FIXTURES / f"{shape}.sql").read_text(encoding="utf-8"))
    connection.commit()
    connection.close()
    return path


def _raw(path: Path) -> sqlite3.Connection:
    connection = sqlite3.connect(path)
    connection.row_factory = sqlite3.Row
    return connection


def _rows(connection, sql: str) -> list[tuple]:
    return [tuple(row) for row in connection.execute(sql)]


def current_fingerprints(tmp: Path) -> dict[str, dict]:
    """The version and schema lines of a FRESH main database and knowledge index."""
    database = Database(tmp / "fresh.db")
    try:
        main_lines = schema_fingerprint(database._connection)
        knowledge_index.KnowledgeIndex(database, None, "fake-embed", [])
        knowledge_lines = [line for line in schema_fingerprint(database._connection)
                           if line.split(" ", 2)[1].rstrip(":").startswith(("knowledge_", "idx_knowledge_"))]
        main_version = user_version(database._connection)
        knowledge_version = meta_version("knowledge_index")[0](database._connection)
    finally:
        database.close()
    return {"main": {"version": main_version, "schema": main_lines},
            "knowledge_index": {"version": knowledge_version, "schema": knowledge_lines}}


def _digest(lines: list[str]) -> str:
    return hashlib.sha256("\n".join(lines).encode()).hexdigest()


# ---------------------------------------------------------------------------------------------------------------------
# the schema of every store is pinned to its last numbered step
# ---------------------------------------------------------------------------------------------------------------------

def test_a_schema_change_needs_a_new_numbered_step(tmp_path):
    recorded = json.loads(RECORDED.read_text(encoding="utf-8"))
    current = current_fingerprints(tmp_path)
    steps = {"main": database_module.MAIN_STEPS, "knowledge_index": knowledge_index.KNOWLEDGE_STEPS}
    for store, now in current.items():
        check_steps(steps[store])
        assert now["version"] == len(steps[store]), store
        then = recorded[store]
        if now["version"] == then["version"]:
            added = sorted(set(now["schema"]) - set(then["schema"]))
            removed = sorted(set(then["schema"]) - set(now["schema"]))
            assert not added and not removed, (
                f"{store}: the schema changed but its version is still {now['version']}: add a numbered step "
                f"(engine/storage/migrations.py) and run `python {Path(__file__).relative_to(ROOT)} --record`.\n"
                f"added: {added}\nremoved: {removed}")
        else:
            assert now["version"] > then["version"], f"{store}: a step was removed ({then['version']} recorded)"
            pytest.fail(f"{store}: version {now['version']} not recorded: run `python "
                        f"{Path(__file__).relative_to(ROOT)} --record`")
        assert then["sha256"] == _digest(then["schema"]), f"{store}: edited by hand"


def test_steps_are_numbered_in_order():
    check_steps([Step(1, "a", lambda c: None), Step(2, "b", lambda c: None)])
    for wrong in ([Step(2, "a", lambda c: None)], [Step(1, "a", lambda c: None), Step(1, "b", lambda c: None)],
                  [Step(1, "a", lambda c: None), Step(3, "b", lambda c: None)]):
        with pytest.raises(ValueError):
            check_steps(wrong)


# ---------------------------------------------------------------------------------------------------------------------
# historical main-database shapes reach the current schema with their rows
# ---------------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("shape", SHAPES)
def test_a_historical_main_database_reaches_the_current_schema(tmp_path, shape):
    path = _old_database(tmp_path / f"{shape}.db", shape)
    with _raw(path) as raw:
        assert user_version(raw) == 0
        before = {"conversations": _rows(raw, "SELECT id, title, model, archived, pinned, created_at, updated_at "
                                              "FROM conversations ORDER BY id"),
                  "messages": _rows(raw, "SELECT seq, id, conversation_id, role, content, created_at FROM messages "
                                         "ORDER BY seq"),
                  "memories": _rows(raw, "SELECT rowid, id, name, description, content FROM memories ORDER BY id"),
                  "audit": _rows(raw, "SELECT id, tool FROM audit_log ORDER BY id")}
    raw.close()
    fresh = Database(tmp_path / "fresh.db")
    expected = schema_fingerprint(fresh._connection)
    fresh.close()

    database = Database(path)
    try:
        connection = database._connection
        assert user_version(connection) == len(database_module.MAIN_STEPS)
        assert schema_fingerprint(connection) == expected                         # the current schema, exactly
        assert _rows(connection, "SELECT id, title, model, archived, pinned, created_at, updated_at FROM conversations "
                                 "ORDER BY id") == before["conversations"]
        assert _rows(connection, "SELECT seq, id, conversation_id, role, content, created_at FROM messages "
                                 "ORDER BY seq") == before["messages"]
        assert _rows(connection, "SELECT rowid, id, name, description, content FROM memories "
                                 "ORDER BY id") == before["memories"]
        assert _rows(connection, "SELECT id, tool FROM audit_log ORDER BY id") == before["audit"]
        assert {row[0] for row in connection.execute("SELECT outcome FROM audit_log")} <= {"ok", "error", "denied"}
        profiles = {row[0] for row in connection.execute("SELECT profile FROM conversations")}
        assert not profiles & {"preciso", "sviluppatore", "bilanciato", "creativo", "conciso"}
        # the same full-text hits: the chat archive (user / assistant texts only) and the memories
        assert database.message_fts
        hits = _rows(connection, "SELECT m.id FROM messages_fts f JOIN messages m ON m.seq = f.rowid "
                                 "WHERE messages_fts MATCH 'glacier' ORDER BY m.id")
        assert [hit[0] for hit in hits] == sorted(row[1] for row in before["messages"]
                                                  if row[3] in ("user", "assistant") and "glacier" in row[4])
        assert len(hits) >= 2
        assert not _rows(connection, "SELECT rowid FROM messages_fts WHERE messages_fts MATCH 'windy OR porto'")  # tool texts are not indexed
        found = _rows(connection, "SELECT m.id FROM memories_fts f JOIN memories m ON m.rowid = f.rowid "
                                  "WHERE memories_fts MATCH 'cobalt OR Reykjavik' ORDER BY m.id")
        assert [hit[0] for hit in found] == ["k1", "k2"]
        # the constraints: memory names unique per user, foreign keys, unique message ids
        connection.execute("INSERT INTO memories (id, name, description, content, user_id, created_at, updated_at) "
                           "VALUES ('n1', 'favourite-colour', 'd', 'c', 'bob', 'x', 'x')")
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute("INSERT INTO memories (id, name, description, content, user_id, created_at, "
                               "updated_at) VALUES ('n2', 'favourite-colour', 'd', 'c', 'bob', 'x', 'x')")
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute("INSERT INTO messages (id, conversation_id, role, created_at) "
                               "VALUES ('x1', 'no-such-chat', 'user', 'x')")
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute("INSERT INTO messages (id, conversation_id, role, created_at) "
                               "VALUES ('m1', 'c1', 'user', 'x')")
        connection.rollback()
    finally:
        database.close()


@pytest.mark.single_file_db
def test_legacy_values_converted_once_and_a_second_open_is_a_no_op(tmp_path):
    path = _old_database(tmp_path / "old.db", "main_pre_memory_names")
    Database(path).close()
    with _raw(path) as raw:
        assert _rows(raw, "SELECT profile FROM conversations WHERE id = 'c1'") == [("precise",)]
        assert _rows(raw, "SELECT outcome FROM audit_log") == [("error",)]
    raw.close()
    data = path.read_bytes()
    reopened = Database(path)
    assert reopened.query("PRAGMA user_version")[0][0] == len(database_module.MAIN_STEPS)
    reopened.close()
    assert path.read_bytes() == data                              # nothing written by the second open
    assert not Path(f"{path}-wal").exists() or Path(f"{path}-wal").stat().st_size == 0


@pytest.mark.single_file_db
def test_an_existing_current_database_is_adopted_without_a_rewrite(tmp_path):
    """A database written before numbered steps already had today's shape: the steps only record the version."""
    path = tmp_path / "current.db"
    Database(path).close()
    with _raw(path) as raw:
        raw.execute("PRAGMA user_version = 0")                    # as the engine before AR-16 left it
        raw.commit()
        schema = schema_fingerprint(raw)
        rows = _rows(raw, "SELECT key, value FROM meta ORDER BY key")
    raw.close()
    database = Database(path)
    try:
        assert user_version(database._connection) == len(database_module.MAIN_STEPS)
        assert schema_fingerprint(database._connection) == schema
        assert _rows(database._connection, "SELECT key, value FROM meta ORDER BY key") == rows
    finally:
        database.close()


# ---------------------------------------------------------------------------------------------------------------------
# crash between steps, a newer database, restore
# ---------------------------------------------------------------------------------------------------------------------

def _column_step(version: int, column: str, fail: bool = False) -> Step:
    def apply(connection):
        connection.execute(f"ALTER TABLE conversations ADD COLUMN {column} TEXT")
        connection.execute("UPDATE conversations SET title = title || '!'")
        if fail:
            raise RuntimeError("power cut")
    return Step(version, f"add {column}", apply)


@pytest.mark.single_file_db
def test_a_crash_between_steps_resumes_at_the_next_open(tmp_path, monkeypatch):
    path = _old_database(tmp_path / "old.db", "main_pre_fts")
    real = len(database_module.MAIN_STEPS)
    monkeypatch.setattr(database_module, "MAIN_STEPS", (*database_module.MAIN_STEPS, _column_step(real + 1, "colour"),
                                                        _column_step(real + 2, "shape", fail=True)))
    with pytest.raises(RuntimeError):
        Database(path)
    with _raw(path) as raw:
        assert user_version(raw) == real + 1                     # the steps before kept, the failed one rolled back whole
        columns = {row[1] for row in raw.execute("PRAGMA table_info(conversations)")}
        assert "colour" in columns and "shape" not in columns
        assert _rows(raw, "SELECT title FROM conversations ORDER BY id") == [("Trip planning!",), ("Scratch!",)]
    raw.close()
    monkeypatch.setattr(database_module, "MAIN_STEPS", (*database_module.MAIN_STEPS[:real + 1],
                                                        _column_step(real + 2, "shape")))
    database = Database(path)
    try:
        assert user_version(database._connection) == real + 2
        assert database.query("SELECT title FROM conversations ORDER BY id")[0][0] == "Trip planning!!"
    finally:
        database.close()


def test_a_database_from_a_newer_engine_is_opened_as_it_is(tmp_path, caplog):
    path = tmp_path / "newer.db"
    Database(path).close()
    with _raw(path) as raw:
        raw.execute("PRAGMA user_version = 99")
        raw.commit()
    raw.close()
    with caplog.at_level(logging.WARNING, logger="engine.storage.migrations"):
        database = Database(path)
    try:
        assert user_version(database._connection) == 99
        assert "newer than this engine" in caplog.text
    finally:
        database.close()


def test_restore_of_an_old_backup_migrates_it(tmp_path):
    old = _old_database(tmp_path / "old.db", "main_pre_user_id")
    database = Database(tmp_path / "live.db")
    try:
        source = sqlite3.connect(old)
        database.restore_from(source)
        source.close()
        assert user_version(database._connection) == len(database_module.MAIN_STEPS)
        assert {row[0] for row in database.query("SELECT id FROM conversations")} == {"c1", "c2"}
        assert "user_id" in {row[1] for row in database.query("PRAGMA table_info(conversations)")}
    finally:
        database.close()


# ---------------------------------------------------------------------------------------------------------------------
# the knowledge index (version in the main file's meta table) and the self's store (its own user_version)
# ---------------------------------------------------------------------------------------------------------------------

def test_the_knowledge_index_versions_itself_in_meta(tmp_path):
    path = tmp_path / "main.db"
    Database(path).close()                                       # the main schema: the index's original tables
    with _raw(path) as raw:
        raw.execute("INSERT INTO knowledge_sources (id, path, status, created_at) VALUES ('s1', '/docs', 'ready', 'x')")
        raw.execute("INSERT INTO knowledge_files (id, source_id, path, mtime, size, indexed_at) "
                    "VALUES ('f1', 's1', '/docs/a.txt', 1.0, 10, 'x')")
        raw.commit()
    raw.close()
    database = Database(path)
    try:
        read = meta_version("knowledge_index")[0]
        assert read(database._connection) == 0
        knowledge_index.KnowledgeIndex(database, None, "fake-embed", [])
        assert read(database._connection) == len(knowledge_index.KNOWLEDGE_STEPS)
        assert user_version(database._connection) == len(database_module.MAIN_STEPS)   # the main version is its own
        columns = {row[1] for row in database.query("PRAGMA table_info(knowledge_files)")}
        assert {"index_version", "content_hash", "doc_date"} <= columns
        assert database.query("SELECT index_version FROM knowledge_files")[0][0] == 1
        before = schema_fingerprint(database._connection)
        changes = database._connection.total_changes
        knowledge_index.KnowledgeIndex(database, None, "fake-embed", [])     # a second start: nothing to do
        assert database._connection.total_changes == changes
        assert schema_fingerprint(database._connection) == before
    finally:
        database.close()


def record() -> None:
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        current = current_fingerprints(Path(tmp))
    payload = {"note": "Schema of each store at its last numbered migration step (AR-16, engine/storage/migrations.py), "
                       "as tests/unit/storage/test_store_migrations.py measures it on a fresh store. Re-record only "
                       "together with a NEW step (--record).",
               **{store: {"version": value["version"], "sha256": _digest(value["schema"]), "schema": value["schema"]}
                  for store, value in current.items()}}
    RECORDED.write_text(json.dumps(payload, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"recorded: {', '.join(f'{k} v{v['version']}' for k, v in current.items())}")


if __name__ == "__main__":
    if "--record" in sys.argv:
        record()
