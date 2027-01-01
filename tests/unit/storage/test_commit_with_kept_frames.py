"""
"cannot commit transaction - SQL statements in progress" (a long combined run, 26/11): a chat space's Database
opened while the event loop was slow. The stall watchdog (engine/core/perf/loop_lag.py) took sys._current_frames();
the dict held its own frame too, a reference cycle, so every thread's frame of that moment stayed alive until the next
garbage collection, with its locals. One of them held the cursor of "PRAGMA journal_mode = WAL", a writing statement
whose row was never read: SQLite keeps it in progress, and a COMMIT on the connection fails while it is.

Both halves are covered: a stall leaves no frame alive, and a Database never leaves a writing statement unread (a
frame kept alive by anything else, a profiler or a traceback, must not break its commits either).
"""

from __future__ import annotations

import gc
import sys
import threading
import weakref

from engine.core.perf.loop_lag import LoopLagMonitor
from engine.storage.database import Database


class _Local:
    """Stands for a cursor held in a local variable of a frame."""


def test_a_recorded_stall_keeps_no_frame_alive():
    ready, go, held = threading.Event(), threading.Event(), {}

    def blocking_code():
        local = _Local()
        held["ref"] = weakref.ref(local)
        ready.set()
        go.wait(5)                                  # the "loop thread", blocked while the watchdog looks

    worker = threading.Thread(target=blocking_code)
    monitor = LoopLagMonitor(threshold_ms=80)
    enabled = gc.isenabled()
    gc.disable()                                    # only a reference cycle could keep the frame now
    try:
        worker.start()
        assert ready.wait(5)
        monitor._loop_thread_id = worker.ident
        monitor._open_stall(0.3)
        go.set()
        worker.join(5)
        assert held["ref"]() is None, "the stall's frame snapshot kept the blocked thread's locals alive"
    finally:
        go.set()
        if enabled:
            gc.enable()
    assert monitor.stats()["stalls"] == 1


def test_a_database_commits_although_the_frames_of_its_opening_stay_alive(tmp_path):
    kept: list = []

    def keep_execute_frames(frame, event, _arg):      # what the watchdog's snapshot did: the frames outlive the calls
        if event == "call" and frame.f_code.co_name == "execute" and frame.f_code.co_filename.endswith(
                "person_split.py"):
            kept.append(frame)
        return None

    previous = sys.gettrace()
    sys.settrace(keep_execute_frames)
    try:
        database = Database(tmp_path / "framework.sqlite3", tmp_path / "person.sqlite3")
    finally:
        sys.settrace(previous)
    try:
        assert kept, "the frames of the opening were not observed"
        assert database.message_fts                 # its own commit at start-up went through
        with database.transaction() as conn:
            conn.execute("INSERT INTO meta (key, value) VALUES ('probe', '1')")
            conn.execute("INSERT INTO conversations (id, title, created_at, updated_at) VALUES ('c1', 't', '', '')")
        assert database.query("SELECT value FROM meta WHERE key = 'probe'")[0]["value"] == "1"
    finally:
        kept.clear()
        database.close()
