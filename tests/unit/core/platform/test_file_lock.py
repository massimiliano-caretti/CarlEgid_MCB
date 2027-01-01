"""
The exclusive file lock (engine/core/platform/file_lock.py): one holder at a time in one process and across
processes; released by release(), and by the OS when the holding process dies (a crash). Temporary files only.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from engine.core.platform import file_lock

ROOT = Path(__file__).resolve().parents[4]
HOLDER = ("import sys, time\n"
          "from engine.core.platform import file_lock\n"
          "held = file_lock.try_lock(sys.argv[1])\n"
          "print('locked' if held else 'refused', flush=True)\n"
          "time.sleep(60)\n")


def test_one_holder_in_one_process(tmp_path):
    path = tmp_path / "store.lock"
    first = file_lock.try_lock(path)
    assert first is not None and first.held
    assert file_lock.try_lock(path) is None                 # a second open of the same file cannot take it
    first.release()
    first.release()                                         # twice: nothing
    again = file_lock.try_lock(path)
    assert again is not None
    again.release()
    assert path.exists()                                    # the lock file is left in place (no data in it)


def test_another_process_holds_it_until_it_dies(tmp_path):
    path = tmp_path / "store.lock"
    holder = subprocess.Popen([sys.executable, "-c", HOLDER, str(path)], cwd=ROOT, stdout=subprocess.PIPE, text=True)
    try:
        assert holder.stdout.readline().strip() == "locked"
        assert file_lock.try_lock(path) is None              # held by the other process
    finally:
        holder.kill()                                        # a crash: the OS frees the lock
        holder.wait(timeout=10)
    taken = file_lock.try_lock(path)
    assert taken is not None
    taken.release()


def test_an_unopenable_path_is_no_lock(tmp_path):
    blocker = tmp_path / "file"
    blocker.write_text("x")
    assert file_lock.try_lock(blocker / "inside.lock") is None   # its folder is a file: no lock, no exception
