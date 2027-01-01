"""
CRIT-4 (owner's finding 2026-12-19, P2): an interruption inside a transaction never leaves half of it for a later
commit. Database.transaction caught only Exception, so a CancelledError (a BaseException) left the first statements
of the block open on the shared connection, and the next transaction committed them. Every transaction helper of
the engine now goes through one shared helper (engine/storage/sql_transaction.py): rollback on any BaseException,
the original exception re-raised.
"""

from __future__ import annotations

import asyncio
import sqlite3

import pytest

from engine.storage.database import Database


def _keys(database: Database) -> set[str]:
    return {row["key"] for row in database.query("SELECT key FROM meta WHERE key LIKE 'crit4_%'")}


@pytest.mark.parametrize("interruption", [asyncio.CancelledError, KeyboardInterrupt, SystemExit, GeneratorExit])
def test_an_interrupted_transaction_is_rolled_back_and_never_committed_later(tmp_path, interruption):
    database = Database(tmp_path / "db.sqlite3")
    try:
        with pytest.raises(interruption):
            with database.transaction() as conn:
                conn.execute("INSERT INTO meta (key, value) VALUES ('crit4_half', '1')")
                raise interruption()
        with database.transaction() as conn:                    # the next, unrelated transaction
            conn.execute("INSERT INTO meta (key, value) VALUES ('crit4_next', '1')")
        assert _keys(database) == {"crit4_next"}
    finally:
        database.close()


def test_the_original_exception_survives_a_failing_rollback():
    from engine.storage.sql_transaction import atomic

    class Broken:
        """A connection whose rollback fails too (a closed or busy file)."""
        in_transaction = True

        def rollback(self):
            raise sqlite3.OperationalError("disk I/O error")

        def commit(self):
            raise AssertionError("never committed")

    with pytest.raises(asyncio.CancelledError):
        with atomic(Broken()):
            raise asyncio.CancelledError()


def test_a_failed_commit_is_rolled_back(tmp_path):
    from engine.storage.sql_transaction import atomic

    connection = sqlite3.connect(tmp_path / "x.sqlite3")
    connection.execute("CREATE TABLE parent (id INTEGER PRIMARY KEY)")
    connection.execute("CREATE TABLE child (parent INTEGER REFERENCES parent(id) DEFERRABLE INITIALLY DEFERRED)")
    connection.execute("PRAGMA foreign_keys = ON")
    with pytest.raises(sqlite3.IntegrityError):
        with atomic(connection):
            connection.execute("INSERT INTO child VALUES (42)")      # violates the deferred key at COMMIT
    assert not connection.in_transaction
    assert connection.execute("SELECT COUNT(*) FROM child").fetchone()[0] == 0
    connection.close()


def test_an_interrupted_repo_index_batch_is_not_committed_by_the_next_write(tmp_path, monkeypatch):
    """The coding repo index (a long-lived connection, commit() after a series of writes): a batch interrupted half
    way was committed by the next unrelated write, leaving files without their symbols marked as current."""
    from engine.coding.repo_index import index_resolve, semantic
    from engine.coding.repo_index.index import RepoIndex

    root = tmp_path / "repo"
    root.mkdir()
    for name in ("a.py", "b.py"):
        (root / name).write_text(f"def {name[0]}():\n    return 1\n", encoding="utf-8")
    index = RepoIndex(root, tmp_path / "index.sqlite3", git_commits=0)
    try:
        real, calls = index_resolve.classify_test_file, []

        def interrupted(path):
            calls.append(path)
            if len(calls) == 2:
                raise KeyboardInterrupt
            return real(path)

        monkeypatch.setattr(index_resolve, "classify_test_file", interrupted)
        with pytest.raises(KeyboardInterrupt):
            index.refresh()
        monkeypatch.setattr(index_resolve, "classify_test_file", real)
        semantic._reset_if_model_changed(index, "some-model")       # an unrelated write that commits
        assert index.query("SELECT path FROM files") == []
    finally:
        index.close()


def test_the_block_cache_survives_a_failed_flush(tmp_path):
    from engine.domains.science.mlresearch.data_builder.cache import BlockCache

    cache = BlockCache(tmp_path)
    try:
        cache._pending = {b"k1": (b"k1", "b", "v", 1.0), b"k2": (b"k2", "b")}      # the second row is malformed
        with pytest.raises(sqlite3.ProgrammingError):
            cache.flush()
        assert not cache._db.in_transaction                     # not left open: the next flush can BEGIN again
        cache._pending = {b"k3": (b"k3", "b", "v", 1.0)}
        cache.flush()
        assert cache.entries() == 1
    finally:
        cache.close()
