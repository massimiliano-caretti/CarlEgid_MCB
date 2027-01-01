"""
The copy taken before a schema migration (engine/storage/migration_snapshot.py, called by migrations.migrate): a store
that already has data is copied consistently to <data dir>/backups/pre_migration/ before its first step runs; a new
store and a store already at the last version are not; a copy that fails stops the migration; the 3 newest copies of
each database are kept and nothing else in the folder is ever deleted.
"""

from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from engine.storage import migration_snapshot
from engine.storage.migrations import Step, add_columns, migrate, user_version

STEPS = (
    Step(1, "notes", lambda c: c.execute("CREATE TABLE IF NOT EXISTS notes (id INTEGER PRIMARY KEY, text TEXT)")),
    Step(2, "colour", lambda c: add_columns(c, {"notes": [("colour", "TEXT")]})),
    Step(3, "size", lambda c: add_columns(c, {"notes": [("size", "INTEGER")]})),
)


def _store(path: Path, version: int) -> sqlite3.Connection:
    """A WAL store at `version`, with two rows."""
    connection = sqlite3.connect(path)
    connection.execute("PRAGMA journal_mode = WAL").fetchone()
    migrate(connection, STEPS[:version], "test")
    connection.execute("INSERT INTO notes (text) VALUES ('one'), ('two')")
    connection.commit()
    return connection


def _folder(tmp_path: Path) -> Path:
    return tmp_path / "backups" / "pre_migration"


def test_a_store_with_data_is_copied_before_its_first_step(tmp_path):
    connection = _store(tmp_path / "chat_history.sqlite3", 1)
    assert not _folder(tmp_path).exists()                        # version 0 -> 1: a new store, no copy
    assert migrate(connection, STEPS, "test") == 3
    copies = migration_snapshot.snapshots(_folder(tmp_path), "chat_history")
    assert len(copies) == 1 and copies[0].name.startswith("chat_history-v1-to-v3-") and copies[0].suffix == ".sqlite"
    with closing(sqlite3.connect(copies[0])) as copy:
        assert user_version(copy) == 1                           # the state the older version left
        assert [row[0] for row in copy.execute("SELECT text FROM notes ORDER BY id")] == ["one", "two"]
        assert copy.execute("PRAGMA journal_mode").fetchone()[0] == "delete"      # one self-contained file
    assert not list(_folder(tmp_path).glob("*.partial"))
    # already at the last version: nothing copied again
    assert migrate(connection, STEPS, "test") == 3
    assert len(list(_folder(tmp_path).iterdir())) == 1
    connection.close()


def test_a_copy_that_fails_stops_the_migration(tmp_path, monkeypatch):
    connection = _store(tmp_path / "failing.sqlite3", 1)

    def full_disk(*args):
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(migration_snapshot, "_copy", full_disk)
    with pytest.raises(migration_snapshot.MigrationSnapshotError, match="migration was not started"):
        migrate(connection, STEPS, "test")
    assert user_version(connection) == 1                         # not one step applied
    assert "colour" not in {row[1] for row in connection.execute("PRAGMA table_info(notes)")}
    connection.close()


def test_the_three_newest_copies_are_kept_and_nothing_else_is_deleted(tmp_path):
    folder = _folder(tmp_path)
    folder.mkdir(parents=True)
    old = [folder / f"kept-v1-to-v2-2026010{day}T000000Z.sqlite" for day in range(1, 5)]
    others = [folder / "notes.txt", folder / "other-v1-to-v2-20260101T000000Z.sqlite",
              folder / "kept-copy-by-hand.sqlite"]
    for path in (*old, *others):
        path.write_text("x")
    connection = _store(tmp_path / "kept.sqlite3", 1)
    migrate(connection, STEPS, "test")
    connection.close()
    names = [path.name for path in migration_snapshot.snapshots(folder, "kept")]
    assert len(names) == 3 and names[0].startswith("kept-v1-to-v3-")      # the new one, then the 2 newest old ones
    assert names[1:] == [old[3].name, old[2].name]
    assert all(path.exists() for path in others)


def test_an_attached_file_is_copied_under_its_path_in_the_data_folder(tmp_path):
    person = tmp_path / "persons" / "main" / "conversations.sqlite3"
    person.parent.mkdir(parents=True)
    sqlite3.connect(person).close()
    connection = _store(tmp_path / "framework.sqlite3", 1)
    connection.execute("ATTACH DATABASE ? AS person", (str(person),))
    connection.execute("CREATE TABLE person.chats (id TEXT)")
    connection.commit()
    migrate(connection, STEPS, "test")
    connection.close()
    assert migration_snapshot.snapshots(_folder(tmp_path), "framework")
    assert migration_snapshot.snapshots(_folder(tmp_path), "persons_main_conversations")


def test_an_in_memory_store_is_migrated_without_a_copy(tmp_path):
    connection = sqlite3.connect(":memory:")
    migrate(connection, STEPS[:1], "test")
    assert migrate(connection, STEPS, "test") == 3 and user_version(connection) == 3
    connection.close()
