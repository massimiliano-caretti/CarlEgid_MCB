"""
The engine's run marker: the next start says in engine.log that the previous engine ended without a clean shutdown,
when it was last alive and, when the crash log holds it, how it ended. From 17 to 24 November four engines died
silently (a native abort) and were found only hours later, with nothing in the log about the death.

  <data>/run/engine_state.json   {"pid", "started", "clean": false} at the start; its modification time is the last
                                  sign of life, touched every HEARTBEAT_S by a daemon thread; {"clean": true, "ended"}
                                  at a clean end
  begin(data_dir) -> RunMarker | None
                                  logs the previous engine's unclean end (a WARNING) and marks this run; None when
                                  another engine still runs on this data (a second start, which will not get the
                                  port: the running engine's marker is left alone)
  RunMarker.end()                 the clean end: any exit that ran Python's shutdown (a signal handled, an error
                                  raised); a native crash, a SIGKILL or a power cut never get here
  RunMarker.end_on_sigterm()      the clean end of a stop (stop_carlegid.sh sends SIGTERM): uvicorn shuts down
                                  gracefully, then raises the SIGTERM again with its default action, which ends the
                                  process at once, before any `finally` (until 2026-12-09 every stop read as an
                                  unclean end at the next start); the handler records the end, then ends the process
                                  by the same signal, as before

The cause of a native crash is read from logs/engine_crash.log (faulthandler, engine/app/main.py): the first
"Fatal Python error" line after the previous engine's own header. Diagnostics only: nothing here stops the start.
"""

from __future__ import annotations

import json
import logging
import os
import signal
import threading
import time
from pathlib import Path

from engine.core.platform.os_support import pid_alive, process_cmdline

logger = logging.getLogger(__name__)

STATE_FILE = "engine_state.json"
CRASH_FILE = "engine_crash.log"
HEARTBEAT_S = 30.0
CRASH_TAIL_BYTES = 256 * 1024          # the crash log is read from its end only
ENGINE_MODULE = "engine.main"


def _stamp(epoch: float) -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(epoch))


def _ago(seconds: float) -> str:
    minutes = int(max(seconds, 0) // 60)
    return f"{minutes // 60} h {minutes % 60} min" if minutes >= 60 else f"{minutes} min"


def running_engine(pid: int) -> bool:
    """A live process with this PID that really is an engine (a PID reused after a reboot is not)."""
    if pid <= 0 or pid == os.getpid() or not pid_alive(pid):
        return False
    return ENGINE_MODULE in " ".join(process_cmdline(pid) or [])


def crash_cause(log_dir: Path, pid: int) -> str:
    """The first "Fatal Python error" line written for this PID in the crash log ("" when there is none)."""
    path = Path(log_dir) / CRASH_FILE
    try:
        with open(path, "rb") as handle:
            handle.seek(max(path.stat().st_size - CRASH_TAIL_BYTES, 0))
            lines = handle.read().decode("utf-8", "replace").splitlines()
    except OSError:
        return ""
    header = f" pid {pid}"
    ours = False
    for line in lines:
        if line.startswith("--- engine started"):
            ours = line.endswith(header)
        elif ours and line.startswith("Fatal Python error"):
            return line.strip()
    return ""


def previous_end(run_dir: Path, log_dir: Path, now: float | None = None) -> tuple[str, bool]:
    """(the line about the previous engine's unclean end or "", whether that engine is still running)."""
    path = Path(run_dir) / STATE_FILE
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
        alive_at = path.stat().st_mtime
    except (OSError, ValueError):
        return "", False                               # first start, or an unreadable marker: nothing to say
    pid = int(state.get("pid") or 0) if isinstance(state, dict) else 0
    if not pid or state.get("clean"):
        return "", False
    if running_engine(pid):
        return "", True
    now = time.time() if now is None else now
    cause = crash_cause(log_dir, pid)
    how = (f"{cause}, see logs/{CRASH_FILE}" if cause else
           "no native crash recorded: a power cut, a kill -9 or the out-of-memory killer")
    started = state.get("started")
    since = f", started {_stamp(float(started))}" if isinstance(started, (int, float)) else ""
    return (f"The previous engine (pid {pid}{since}) ended without a clean shutdown; last sign of life "
            f"{_stamp(alive_at)}, {_ago(now - alive_at)} ago ({how})"), False


class RunMarker:
    def __init__(self, path: Path):
        self.path = path
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._beat, name="run-marker", daemon=True)

    def _write(self, state: dict) -> None:
        temporary = self.path.with_suffix(".tmp")
        temporary.write_text(json.dumps(state), encoding="utf-8")
        os.replace(temporary, self.path)

    def start(self) -> "RunMarker":
        self._write({"pid": os.getpid(), "started": time.time(), "clean": False})
        self._thread.start()
        return self

    def _beat(self) -> None:
        while not self._stop.wait(HEARTBEAT_S):
            try:
                os.utime(self.path)
            except OSError:
                pass

    def end(self) -> None:
        self._stop.set()
        try:
            state = json.loads(self.path.read_text(encoding="utf-8"))
            if state.get("pid") == os.getpid():          # never another engine's marker
                self._write({**state, "clean": True, "ended": time.time()})
        except (OSError, ValueError) as exc:
            logger.warning("Clean end not recorded: %s", exc)


    def end_on_sigterm(self) -> None:
        """SIGTERM records the clean end, then ends the process by that signal's default action (module docstring).
        POSIX and the main thread only; elsewhere nothing changes."""
        if not hasattr(signal, "SIGTERM") or threading.current_thread() is not threading.main_thread():
            return

        def ended(signum, _frame) -> None:
            self.end()
            signal.signal(signum, signal.SIG_DFL)
            signal.raise_signal(signum)

        signal.signal(signal.SIGTERM, ended)


def begin(data_dir: Path | str) -> RunMarker | None:
    """At the start (module docstring). Never raises."""
    try:
        run_dir = Path(data_dir) / "run"
        run_dir.mkdir(parents=True, exist_ok=True)
        line, other_running = previous_end(run_dir, Path(data_dir) / "logs")
        if other_running:
            return None
        if line:
            logger.warning(line)
        return RunMarker(run_dir / STATE_FILE).start()
    except Exception as exc:                            # diagnostics only
        logger.warning("Run marker not set up: %s", exc)
        return None


__all__ = ["HEARTBEAT_S", "RunMarker", "begin", "crash_cause", "previous_end", "running_engine"]
