"""
A command that is only waiting (agent.idle_command_s, 90 s; run_shell).

Trial 2026-12-31: a command that started Godot in a folder without a project opened its project manager, which waits for
a user nobody shows it to. The call waited 9 minutes 42 seconds, until the turn's time ended; its own limit is 600 s.
The same happens to any program that opens a window, a menu or a prompt: no output, no work, no end.

    watch(process, captured, idle_s)    returns the seconds it has waited once the whole process tree did nothing for
                                        idle_s: no output, no new or ended process (one that began and ended between
                                        two looks included), almost no processor time
                                        (BUSY_SHARE of one core; that Godot used 1.2%), no bytes read or written
    may_judge(command, plan, ...)       only a command whose silence can only mean that: no network (a download or a
                                        server's answer is waited for in silence), no GPU, no container (its work is
                                        not in the client's process), and nothing in the line that waits on purpose

Looked at every CHECK_S seconds, in a thread: a command that ends sooner pays nothing.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from pathlib import Path
from typing import Any, Coroutine

logger = logging.getLogger(__name__)

BUSY_SHARE = 0.03            # of one core over the window: below it the tree is only waiting
IO_BYTES = 256 * 1024        # read or written in the window: it is doing something
CHECK_S = 5.0
# Words of a line that waits on purpose, or for something outside its own processes
WAITS = re.compile(r"\b(?:sleep|wait|timeout|watch|flock|inotifywait|tail\s+(?:-\w+\s+)*(?:-f|-F|--follow)|at|batch|read|"
                   r"systemctl|systemd-run|journalctl|docker|podman|ssh|scp|rsync|nc|curl|wget|ollama|gdb|strace)\b|"
                   r"time\.sleep|setTimeout")
NOTE = ("[CarlEgid: stopped because it was doing nothing: for {idle:.0f} seconds no output and no work. A program that waits "
        "like this usually opened a window, a menu or a prompt, and nobody can answer it here. Do not run the same "
        "line again: use the program's options for running without a window and for ending by itself (such as --version, "
        "--quit-after, --batch, -y), or shell_session for a program that must stay open. If it was waiting on purpose, "
        "repeat it with timeout_s.]")


def may_judge(command: str, plan: Any, gpu: bool = False, asked_limit: bool = False) -> bool:
    return not (asked_limit or gpu or plan.network or getattr(plan, "limited_hosts", None) or plan.container_engine
                or getattr(plan, "session", None) is not None or WAITS.search(command or ""))


def _reaped(pid: int) -> float:
    """A number that grows whenever a child of the process ends: on Linux its page faults, which even a program of a
    millisecond has; elsewhere the processor time of the ended children. 0 = cannot tell."""
    try:
        fields = Path(f"/proc/{pid}/stat").read_text().rpartition(")")[2].split()
        return float(fields[8])                      # cminflt
    except (OSError, IndexError, ValueError):
        pass
    import psutil
    try:
        spent = psutil.Process(pid).cpu_times()
        return float(getattr(spent, "children_user", 0) + getattr(spent, "children_system", 0))
    except psutil.Error:
        return 0.0


def _look(pid: int) -> tuple[frozenset[int], float, int, float] | None:
    """(processes of the tree, their processor seconds, bytes read and written, their ended children); None = cannot
    tell."""
    import psutil

    try:
        root = psutil.Process(pid)
        tree = [root, *root.children(recursive=True)]
    except psutil.Error:
        return None
    seconds, moved, ended, seen = 0.0, 0, 0.0, set()
    for one in tree:
        try:
            with one.oneshot():
                spent = one.cpu_times()
                seconds += spent.user + spent.system
                counters = one.io_counters() if hasattr(one, "io_counters") else None
        except psutil.NoSuchProcess:
            continue                                 # ended meanwhile: the set of processes changes, so it is not idle
        except psutil.Error:
            return None                              # a process whose work cannot be read is never judged
        if counters is not None:
            moved += getattr(counters, "read_chars", counters.read_bytes) + getattr(counters, "write_chars",
                                                                                    counters.write_bytes)
        ended += _reaped(one.pid)
        seen.add(one.pid)
    return frozenset(seen), seconds, moved, ended


async def watch(process: Any, captured: Any, idle_s: float) -> float:
    """Ends only when the tree has been idle for idle_s (then the seconds of idleness); else it is cancelled."""
    step = min(CHECK_S, max(0.05, idle_s / 4))
    await asyncio.sleep(step)
    since, before, written = time.monotonic(), await asyncio.to_thread(_look, process.pid), captured.total
    while True:
        await asyncio.sleep(step)
        now = await asyncio.to_thread(_look, process.pid)
        elapsed = time.monotonic() - since
        if (now is None or before is None or captured.total != written or now[0] != before[0]
                or now[3] != before[3] or now[1] - before[1] > BUSY_SHARE * max(elapsed, idle_s / 4) or now[2] - before[2] > IO_BYTES):
            since, before, written = time.monotonic(), now, captured.total
        elif elapsed >= idle_s:
            return elapsed


class Idle(asyncio.TimeoutError):
    """The command was stopped for doing nothing, before its time limit."""

    def __init__(self, idle_for: float, ran_for: float):
        super().__init__(f"idle for {idle_for:.0f} s")
        self.idle_for, self.ran_for = idle_for, ran_for

    def note(self) -> str:
        return NOTE.format(idle=self.idle_for)


async def finish_or_idle(finishing: Coroutine, process: Any, captured: Any, timeout_s: float, idle_s: float) -> None:
    """Waits for the end of the command: Idle when it only waits, asyncio.TimeoutError at its time limit."""
    started = time.monotonic()
    end, idle = asyncio.ensure_future(finishing), asyncio.ensure_future(watch(process, captured, idle_s))
    try:
        await asyncio.wait({end, idle}, timeout=timeout_s, return_when=asyncio.FIRST_COMPLETED)
        if idle.done() and not end.done() and idle.exception() is not None:     # the watch failed: the limit alone
            logger.debug("Idle watch ended: %s", idle.exception())
            left = timeout_s - (time.monotonic() - started)
            await asyncio.wait({end}, timeout=max(0.0, left))
        if end.done():
            return await end
        if idle.done() and idle.exception() is None:
            raise Idle(idle.result(), time.monotonic() - started)
        raise asyncio.TimeoutError
    finally:
        for task in (end, idle):
            if not task.done():
                task.cancel()
        await asyncio.gather(end, idle, return_exceptions=True)


__all__ = ["BUSY_SHARE", "Idle", "NOTE", "finish_or_idle", "may_judge", "watch"]
