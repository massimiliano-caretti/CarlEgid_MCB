"""
RLIMIT_NPROC counts threads (found by the fresh-installation check: without a systemd user scope the prlimit fallback
set nproc to this user's PROCESSES + 1024, below the threads a desktop already runs, and bubblewrap's own clone failed
with "Creating new namespace failed: Resource temporarily unavailable").
"""

from __future__ import annotations

import os
import subprocess
import sys
import threading

import pytest

from engine.sandbox.core import limits

pytestmark = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="reads /proc")


def test_the_count_includes_every_thread_of_this_process():
    release = threading.Event()
    workers = [threading.Thread(target=release.wait) for _ in range(20)]
    for worker in workers:
        worker.start()
    try:
        assert limits._threads(f"/proc/{os.getpid()}") >= 21
        assert limits._user_process_count() >= limits._threads(f"/proc/{os.getpid()}")
    finally:
        release.set()
        for worker in workers:
            worker.join()


def test_the_prlimit_fallback_leaves_room_for_a_new_process(monkeypatch):
    monkeypatch.setattr(limits, "systemd_scope_works", lambda: False)
    prefix, mechanisms = limits.limits_prefix(limits.ResourceLimits(cpu_s=60, memory_mb=0, open_files=0,
                                                                    processes=64, file_size_mb=0))
    if "prlimit" not in mechanisms:
        pytest.skip("no prlimit on this machine")
    done = subprocess.run([*prefix, sys.executable, "-c", "import os; os.fork() or os._exit(0)"], capture_output=True,
                          text=True, timeout=60)
    assert done.returncode == 0, done.stderr


def test_an_unreadable_process_counts_as_one(tmp_path):
    assert limits._threads(str(tmp_path / "gone")) == 1
