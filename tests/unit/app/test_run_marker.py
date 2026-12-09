"""
engine/app/run_marker.py: the next start says that the previous engine ended without a clean shutdown (when it was
last alive, the native crash when the crash log has it), never about a clean end, never about an engine still running;
a PID reused by another program is not an engine.
"""

from __future__ import annotations

import json
import logging
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

from engine.app import run_marker


def _state(tmp_path, **state) -> None:
    (tmp_path / "run").mkdir(exist_ok=True)
    (tmp_path / "run" / run_marker.STATE_FILE).write_text(json.dumps(state), encoding="utf-8")


def _dead_pid() -> int:
    pid = 4_000_000
    while run_marker.pid_alive(pid):
        pid -= 1
    return pid


def test_an_unclean_end_is_logged_with_the_last_sign_of_life_and_the_native_cause(tmp_path, caplog):
    pid = _dead_pid()
    _state(tmp_path, pid=pid, started=time.time() - 7200, clean=False)
    alive_at = time.time() - 3 * 3600 - 38 * 60
    os.utime(tmp_path / "run" / run_marker.STATE_FILE, (alive_at, alive_at))
    (tmp_path / "logs").mkdir()
    (tmp_path / "logs" / run_marker.CRASH_FILE).write_text(
        f"--- engine started 2026-11-23 22:39:46 pid {pid}\nFatal Python error: Aborted\n\nThread 0x1 (most recent "
        f"call first):\n--- engine started 2026-11-24 10:35:42 pid {pid + 1}\n", encoding="utf-8")
    with caplog.at_level(logging.WARNING, logger=run_marker.__name__):
        marker = run_marker.begin(tmp_path)
    try:
        line = " ".join(record.getMessage() for record in caplog.records)
        assert f"pid {pid}" in line and "without a clean shutdown" in line and "3 h 38 min ago" in line
        assert "Fatal Python error: Aborted" in line
        state = json.loads((tmp_path / "run" / run_marker.STATE_FILE).read_text(encoding="utf-8"))
        assert state["pid"] == os.getpid() and state["clean"] is False
    finally:
        marker.end()
    assert json.loads((tmp_path / "run" / run_marker.STATE_FILE).read_text(encoding="utf-8"))["clean"] is True


def test_without_a_crash_record_the_other_causes_are_named(tmp_path):
    _state(tmp_path, pid=_dead_pid(), started=time.time(), clean=False)
    line, running = run_marker.previous_end(tmp_path / "run", tmp_path / "logs")
    assert not running and "no native crash recorded" in line


def test_a_clean_end_and_a_first_start_say_nothing(tmp_path, caplog):
    with caplog.at_level(logging.WARNING, logger=run_marker.__name__):
        run_marker.begin(tmp_path).end()                       # first start, then a clean end
        run_marker.begin(tmp_path).end()                       # the next start after it
    assert not caplog.records


def test_an_engine_still_running_keeps_its_marker(tmp_path, monkeypatch):
    _state(tmp_path, pid=12345, started=time.time(), clean=False)
    monkeypatch.setattr(run_marker, "running_engine", lambda pid: pid == 12345)
    assert run_marker.begin(tmp_path) is None
    assert json.loads((tmp_path / "run" / run_marker.STATE_FILE).read_text(encoding="utf-8"))["pid"] == 12345


def test_a_pid_reused_by_another_program_is_not_an_engine():
    other = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        assert run_marker.running_engine(other.pid) is False       # alive, but not engine.main
    finally:
        other.kill()
        other.wait()
    assert run_marker.running_engine(os.getpid()) is False        # this process itself is never "the previous"
    assert run_marker.running_engine(_dead_pid()) is False


def test_the_heartbeat_moves_the_last_sign_of_life(tmp_path, monkeypatch):
    monkeypatch.setattr(run_marker, "HEARTBEAT_S", 0.02)
    marker = run_marker.begin(tmp_path)
    path = tmp_path / "run" / run_marker.STATE_FILE
    os.utime(path, (1, 1))
    for _ in range(100):
        if path.stat().st_mtime > 1:
            break
        time.sleep(0.02)
    marker.end()
    assert path.stat().st_mtime > 1


def test_a_stop_by_sigterm_is_a_clean_end_and_still_ends_the_process(tmp_path):
    """stop_carlegid.sh sends SIGTERM; uvicorn shuts down, restores the handler it found and raises the signal again.
    Before 2026-12-09 that handler was the default action: the process died before main()'s `finally`, and every
    stop read as an unclean end at the next start (31 times in engine.log)."""
    if not hasattr(signal, "SIGTERM") or sys.platform == "win32":
        return
    child = (
        "import signal, sys\n"
        f"sys.path.insert(0, {str(Path(__file__).resolve().parents[3])!r})\n"
        "from engine.app import run_marker\n"
        f"marker = run_marker.begin({str(tmp_path)!r})\n"
        "marker.end_on_sigterm()\n"
        "captured = []\n"
        "found = signal.signal(signal.SIGTERM, lambda s, f: captured.append(s))   # uvicorn's handle_exit\n"
        "signal.raise_signal(signal.SIGTERM)                                       # the stop arrives\n"
        "signal.signal(signal.SIGTERM, found)                                      # uvicorn restores the handler\n"
        "for s in captured:\n"
        "    signal.raise_signal(s)                                                # and raises the signal again\n"
        "print('not reached', flush=True)\n")
    done = subprocess.run([sys.executable, "-c", child], capture_output=True, text=True, timeout=60)
    assert done.returncode == -signal.SIGTERM, done.stderr
    assert "not reached" not in done.stdout
    state = json.loads((tmp_path / "run" / run_marker.STATE_FILE).read_text(encoding="utf-8"))
    assert state["clean"] is True and state["ended"] >= state["started"]
