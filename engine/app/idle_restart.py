"""
The guarded restart the owner asks from a page (UNS-17: Settings > llama.cpp switches): a detached helper waits until
nobody chats (stop_guard.reasons empty, the check every stop of CarlEgid goes through), then stops
CarlEgid and starts it again (engine/app/launch.py, without opening a browser: the open page reconnects by itself).

  python -m engine.app.idle_restart [--check-every-s 30] [--max-wait-s 43200]

Its state is <data_dir>/run/idle_restart.json: {pid, requested_at, state, waiting_for, checked_at}, state one of
waiting | restarting | done | gave_up | cancelled | not_running. One at a time: a request while one waits gets the
waiting one; a DELETE cancels it (SIGTERM). The stop itself checks the guard again (a chat that started in between: it
waits on). Only a running CarlEgid is restarted: one that is not running (stopped meanwhile) is never started from here.
"""

from __future__ import annotations

import argparse
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Callable

STATE_FILE = "idle_restart.json"
WAITING, RESTARTING, DONE, GAVE_UP, CANCELLED = "waiting", "restarting", "done", "gave_up", "cancelled"
NOT_RUNNING = "not_running"
CHECK_EVERY_S, MAX_WAIT_S = 30.0, 12 * 3600.0
START_GRACE_S = 60.0                     # a request whose helper has not written its pid yet still counts as waiting


def state_path(data_dir: Path) -> Path:
    return Path(data_dir) / "run" / STATE_FILE


def _write(data_dir: Path, **state) -> dict:
    from engine.core.atomic_write import atomic_write

    path = state_path(data_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write(path, json.dumps(state, indent=1))
    return state


def _alive(pid) -> bool:
    from engine.core.platform import os_support

    return isinstance(pid, int) and pid > 0 and os_support.pid_alive(pid)


def status(data_dir: Path) -> dict:
    """The last request's state ({"state": ""} when there was none); a waiting helper that died reads as cancelled."""
    try:
        state = json.loads(state_path(data_dir).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"state": ""}
    if state.get("state") in (WAITING, RESTARTING) and not _alive(state.get("pid")) \
            and time.time() - float(state.get("requested_at") or 0) > START_GRACE_S:
        state["state"] = CANCELLED
    return state


def _spawn(data_dir: Path) -> int:
    from engine.app.launch import PROJECT_DIR
    from engine.core.platform import os_support

    logs = Path(data_dir) / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    with open(logs / "idle_restart.log", "ab") as log:
        process = subprocess.Popen([sys.executable, "-m", "engine.app.idle_restart"], cwd=PROJECT_DIR,
                                   stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                                   **os_support.detached_options())
    return process.pid


def schedule(data_dir: Path, spawn: Callable[[Path], int] | None = None) -> dict:
    """Starts the helper (or returns the one already waiting); spawn: _spawn, looked up at each call."""
    current = status(data_dir)
    if current.get("state") in (WAITING, RESTARTING):
        return current
    _write(data_dir, pid=None, requested_at=time.time(), state=WAITING, waiting_for=[])
    pid = (spawn or _spawn)(Path(data_dir))
    return {**status(data_dir), "pid": pid}


def cancel(data_dir: Path) -> dict:
    current = status(data_dir)
    if current.get("state") == WAITING and _alive(current.get("pid")):
        try:
            os.kill(int(current["pid"]), signal.SIGTERM)
        except OSError:
            pass
        current = _write(data_dir, **{**current, "state": CANCELLED})
    return current


# --------------------------------------------------------------------------- #
# The helper
# --------------------------------------------------------------------------- #

def run(config: dict, check_every_s: float = CHECK_EVERY_S, max_wait_s: float = MAX_WAIT_S,
        sleep: Callable[[float], None] = time.sleep, reasons: Callable | None = None,
        stop: Callable | None = None, start: Callable | None = None, running: Callable | None = None) -> int:
    from engine.app import launch, stop_guard

    reasons, stop, start = reasons or stop_guard.reasons, stop or launch.stop, start or launch.start
    running = running or (lambda cfg: launch.is_carlegid_process("engine", launch.read_pid(cfg, "engine")))
    data_dir = launch.data_dir(config)
    requested = float(status(data_dir).get("requested_at") or time.time())
    deadline = time.monotonic() + max_wait_s
    while True:
        found = reasons(config)
        if found:
            _write(data_dir, pid=os.getpid(), requested_at=requested, state=WAITING, waiting_for=found,
                   checked_at=time.time())
            if time.monotonic() >= deadline:
                _write(data_dir, pid=os.getpid(), requested_at=requested, state=GAVE_UP, waiting_for=found)
                return 1
            sleep(check_every_s)
            continue
        if not running(config):                       # stopped meanwhile: never started from here
            _write(data_dir, pid=os.getpid(), requested_at=requested, state=NOT_RUNNING, waiting_for=[])
            return 1
        _write(data_dir, pid=os.getpid(), requested_at=requested, state=RESTARTING, waiting_for=[])
        if stop(config) == stop_guard.BUSY:          # a chat started in between: wait again
            sleep(check_every_s)
            continue
        start(config, browser=False)
        _write(data_dir, pid=os.getpid(), requested_at=requested, state=DONE, waiting_for=[], done_at=time.time())
        return 0


def main(argv: list[str] | None = None) -> int:
    from engine.app import launch

    parser = argparse.ArgumentParser(prog="python -m engine.app.idle_restart",
                                     description="Restart CarlEgid once nobody chats.")
    parser.add_argument("--check-every-s", type=float, default=CHECK_EVERY_S)
    parser.add_argument("--max-wait-s", type=float, default=MAX_WAIT_S)
    arguments = parser.parse_args(argv)
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    return run(launch.load_config(), arguments.check_every_s, arguments.max_wait_s)


if __name__ == "__main__":
    sys.exit(main())
