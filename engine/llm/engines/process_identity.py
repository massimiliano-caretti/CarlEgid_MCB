"""
The identity of a server CarlEgid started (RT-2, with engines.runtime_coordinator on): PID + start time + port + the
program it really is, checked before any new start and before a signal.

PID and start time already make one process (a reused PID has another start time: lifecycle.owned). What they do not
say is what the process became after it started: a wrapper (`uv run`, `conda run`, a shell script) execs into the
server, and vLLM renames its process title. So the program is NOT taken from the start command, nor from the title: it
is read from the process itself (/proc/<pid>/exe through psutil) once the server answered GET /health, when every exec
is done, and kept in owned.json beside the port it answers on ("exe"; the previous version ignores the key).

  verify(entry)      "" = the recorded process, or why not. A program that changed is not ours only when the
                     process does not listen on the recorded port either (an exec after the record never drops our
                     own server); a program or a socket that cannot be read decides nothing (as before)
  port_problem(...)  before a start: another process listening on the port the new server would take (it would
                     fail to bind, or its GET /health would pass for ours) -> nothing starts, the reason names it

The listening sockets are read with psutil.net_connections (this user's processes; another user's socket shows no
PID: "another program"). No reader (a lifecycle given a fake host without one), or a reading the platform refuses,
decides nothing.
"""

from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)


class IdentityReader:
    """The operating system side (tests replace it): the program of a process, the processes listening on a port."""

    def exe(self, pid: int) -> str | None:
        import psutil

        try:
            return psutil.Process(pid).exe() or None
        except (psutil.Error, OSError):
            return None

    def family(self, pid: int) -> set[int]:
        """The process and its descendants (a server whose listener is a child: vLLM's API server, a wrapper)."""
        import psutil

        try:
            process = psutil.Process(pid)
            return {pid, *(child.pid for child in process.children(recursive=True))}
        except (psutil.Error, OSError):
            return {pid}

    def listeners(self, port: int) -> list[int | None] | None:
        """The PIDs listening on `port` (None in the list: a process of another user); None = not readable."""
        import psutil

        try:
            rows = psutil.net_connections(kind="inet")
        except (psutil.Error, OSError):
            return None
        return [row.pid for row in rows
                if row.status == psutil.CONN_LISTEN and row.laddr and int(row.laddr.port) == int(port)]


def _family(reader: Any, pids: set[int]) -> set[int]:
    found: set[int] = set()
    for pid in pids:
        found |= reader.family(pid) if callable(getattr(reader, "family", None)) else {pid}
    return found


def _exe(reader: Any, pid: int | None) -> str | None:
    return reader.exe(pid) if reader is not None and pid is not None and callable(getattr(reader, "exe", None)) \
        else None


def record(reader: Any, pid: int) -> dict[str, Any]:
    """What the process is now (called once its server answers): {"exe": path} or {} when not readable."""
    exe = _exe(reader, pid)
    return {"exe": exe} if exe else {}


def listens(reader: Any, pid: int, port: int) -> bool | None:
    """`pid` (or one of its children) listens on `port`; None = not known."""
    found = reader.listeners(port) if reader is not None else None
    if found is None:
        return None
    family = _family(reader, {pid})
    return any(listener in family for listener in found if listener is not None)


def verify(reader: Any, entry: dict[str, Any]) -> str:
    """"" = the process of `entry` is the one CarlEgid recorded (module docstring), else why not."""
    recorded = str(entry.get("exe") or "")
    if not recorded or reader is None:
        return ""
    pid = int(entry.get("pid") or 0)
    now = _exe(reader, pid)
    if not now or now == recorded:
        return ""
    port = int(entry.get("port") or 0)
    if port and listens(reader, pid, port) is not False:          # it still answers there, or cannot be told: ours
        logger.info("pid %s is now %s (recorded %s): still CarlEgid's (port %s)", pid, now, recorded, port)
        return ""
    return f"pid {pid} is now {now}, not the recorded {recorded}, and does not listen on port {port}"


def port_problem(reader: Any, port: int, ours: set[int] | None = None) -> str:
    """"" = nobody else listens on `port`; else who does (a new server would not be ours)."""
    found = reader.listeners(port) if reader is not None and port else None
    if not found:
        return ""
    family = _family(reader, set(ours or ()))
    others = [pid for pid in found if pid is None or pid not in family]
    if not others:
        return ""
    who = "another user's program" if others[0] is None else f"pid {others[0]}"
    exe = _exe(reader, others[0])
    return f"port {port} is already taken by {who}{f' ({exe})' if exe else ''}"


__all__ = ["IdentityReader", "listens", "port_problem", "record", "verify"]
