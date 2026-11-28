"""
Database.backup_to (I217 M1 f): the copy is complete and consistent, and the engine's own queries are NOT held while
it runs (the backup reads through its own connection; before, it held the engine's lock for the whole copy).
"""

from __future__ import annotations

import sqlite3
import threading
import time

from engine.storage.database import Database


def test_backup_is_complete_and_never_holds_the_engine_lock(tmp_path):
    database = Database(tmp_path / "carlegid.db")
    with database.transaction() as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS bulk (n INTEGER, text TEXT)")
        conn.executemany("INSERT INTO bulk VALUES (?, ?)", [(i, "x" * 2000) for i in range(20000)])
    copies, waits = [], []

    def backup():
        database.backup_to(tmp_path / "copy.db")
        copies.append(True)

    worker = threading.Thread(target=backup)
    worker.start()
    while worker.is_alive():
        started = time.perf_counter()
        database.query("SELECT 1")                          # what the event loop does meanwhile
        waits.append(time.perf_counter() - started)
        time.sleep(0.001)
    worker.join()
    assert copies and max(waits) < 0.05
    copy = sqlite3.connect(tmp_path / "copy.db")
    try:
        assert copy.execute("SELECT COUNT(*), SUM(n) FROM bulk").fetchone() == (20000, sum(range(20000)))
        assert copy.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    finally:
        copy.close()
    database.close()
