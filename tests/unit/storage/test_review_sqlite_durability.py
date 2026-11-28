"""
The engine database runs with WAL + synchronous=NORMAL, and a system job folds the write-ahead log back and truncates
it at start and then once a day.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from engine.storage.database import Database


def test_database_uses_wal_and_normal_sync(tmp_path):
    database = Database(tmp_path / "carlegid.db")
    try:
        assert database.query("PRAGMA journal_mode")[0][0] == "wal"
        assert database.query("PRAGMA synchronous")[0][0] == 1          # 1 = NORMAL (2 = FULL)
    finally:
        database.close()


def test_checkpoint_truncates_the_wal(tmp_path):
    database = Database(tmp_path / "carlegid.db")
    try:
        with database.transaction() as connection:
            connection.execute("CREATE TABLE filler (x TEXT)")
            connection.executemany("INSERT INTO filler VALUES (?)", [("x" * 500,)] * 2000)
        wal = tmp_path / "carlegid.db-wal"
        assert wal.stat().st_size > 0
        busy, _, _ = database.checkpoint()
        assert busy == 0 and wal.stat().st_size == 0
        assert database.query("SELECT COUNT(*) FROM filler")[0][0] == 2000
    finally:
        database.close()


def test_checkpoint_job_is_registered_daily_and_runs():
    from engine import main

    jobs = {}

    class Scheduler:
        def add_system_job(self, name, interval_s, action, run_soon=False):
            jobs[name] = (interval_s, action, run_soon)

        def start_background_job(self, *args, **kwargs):
            return None

    calls = []
    services = SimpleNamespace(scheduler=Scheduler(), database=SimpleNamespace(checkpoint=lambda: calls.append(1)))
    try:
        main.register_system_jobs(services)
    except AttributeError:
        pass                                         # later jobs need real services: the checkpoint is registered first
    interval, action, run_soon = jobs["Database checkpoint"]
    assert interval == 24 * 3600 and run_soon
    asyncio.run(action())
    assert calls == [1]
