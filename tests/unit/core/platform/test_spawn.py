"""
PERF1 engine/core/platform/spawn.start: a child started from a worker thread behaves as asyncio's own process for its
async callers (output, exit code, streams, kill and reap, the process group), a start cancelled while the thread
spawns leaves no child, uvloop's loop is not held by the fork, and Windows keeps asyncio.create_subprocess_exec.
"""

from __future__ import annotations

import asyncio
import os
import re
import subprocess
import sys
import time
from pathlib import Path

import pytest

from engine.core.platform import spawn
from engine.core.platform.os_support import new_session_options, pid_alive
from engine.core.platform.processes import terminate_process_group

PIPE = asyncio.subprocess.PIPE
PRINT = [sys.executable, "-c", "import sys; sys.stdout.write('out'); sys.stderr.write('err'); sys.exit(3)"]
SLEEPER = [sys.executable, "-c", "import time; time.sleep(60)"]

posix = pytest.mark.skipif(os.name == "nt", reason="the thread start is POSIX only")


@posix
def test_communicate_gives_both_streams_and_the_exit_code_like_asyncio():
    async def both():
        mine = await spawn.start(*PRINT, stdin=subprocess.DEVNULL, stdout=PIPE, stderr=PIPE, **new_session_options())
        theirs = await asyncio.create_subprocess_exec(*PRINT, stdin=subprocess.DEVNULL, stdout=PIPE, stderr=PIPE)
        return await mine.communicate(), mine.returncode, await theirs.communicate(), theirs.returncode
    mine, code, theirs, their_code = asyncio.run(both())
    assert mine == theirs == (b"out", b"err") and code == their_code == 3


@posix
def test_stdout_streams_and_input_reaches_stdin():
    async def scenario():
        echo = await spawn.start(sys.executable, "-c", "import sys; sys.stdout.write(sys.stdin.read().upper())",
                                 stdin=PIPE, stdout=PIPE)
        said = await echo.communicate(b"hello")
        lines = await spawn.start(sys.executable, "-c", "print('a'); print('b')", stdout=PIPE,
                                  stderr=subprocess.DEVNULL)
        first = await lines.stdout.readline()
        rest = await lines.stdout.read()
        return said, first, rest, await lines.wait(), lines.stderr
    said, first, rest, code, stderr = asyncio.run(scenario())
    assert said == (b"HELLO", None) and (first, rest, code, stderr) == (b"a\n", b"b\n", 0, None)


@posix
def test_the_process_group_is_killed_and_reaped():
    async def scenario():
        process = await spawn.start(*SLEEPER, stdout=PIPE, stderr=PIPE, **new_session_options())
        assert process.returncode is None and os.getpgid(process.pid) == process.pid    # its own session
        await terminate_process_group(process, wait_s=5)
        return process
    process = asyncio.run(scenario())
    assert process.returncode is not None and process.returncode < 0 and not pid_alive(process.pid)


@posix
def test_a_start_cancelled_while_the_thread_spawns_leaves_no_child(monkeypatch):
    started: list[subprocess.Popen] = []
    real = subprocess.Popen

    def slow(*args, **kwargs):
        child = real(*args, **kwargs)
        started.append(child)
        time.sleep(0.3)                           # the caller is cancelled meanwhile
        return child

    monkeypatch.setattr(spawn.subprocess, "Popen", slow)

    async def scenario():
        task = asyncio.create_task(spawn.start(*SLEEPER, stdout=PIPE, **new_session_options()))
        await asyncio.sleep(0.1)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        for _ in range(100):
            if started and started[0].poll() is not None:
                break
            await asyncio.sleep(0.02)
    asyncio.run(scenario())
    assert started and started[0].returncode is not None and not pid_alive(started[0].pid)


@posix
def test_uvloop_is_not_held_while_the_child_starts():
    uvloop = pytest.importorskip("uvloop")

    async def worst_lag():
        worst, done = [0.0], asyncio.Event()

        async def probe():
            while not done.is_set():
                before = time.perf_counter()
                await asyncio.sleep(0.001)
                worst[0] = max(worst[0], time.perf_counter() - before - 0.001)
        watcher = asyncio.create_task(probe())
        await asyncio.sleep(0.01)
        process = await spawn.start("/bin/true", stdout=PIPE, **new_session_options())
        await process.communicate()
        done.set()
        await watcher
        return worst[0], process.returncode
    lag, code = uvloop.run(worst_lag())
    assert code == 0 and lag < 0.5                # a lower bound only: the measure is the bench case


def test_windows_keeps_asyncio_own_start(monkeypatch):
    calls = []

    async def fake(*args, **kwargs):
        calls.append((args, kwargs))
        return "process"

    monkeypatch.setattr(spawn, "is_windows", lambda: True)
    monkeypatch.setattr(spawn.asyncio, "create_subprocess_exec", fake)
    assert asyncio.run(spawn.start("ffmpeg", "-i", "x", stdout=PIPE)) == "process"
    assert calls == [(("ffmpeg", "-i", "x"), {"stdin": None, "stdout": PIPE, "stderr": None})]


class _Victimising:
    """A Popen pipe whose close() first opens a file: it takes the lowest free number, as another thread's open()
    does in the live engine. A second close of the pipe's number would close that file (ONE CLOSE PER PIPE)."""

    def __init__(self, real, victims: list[int]):
        self._real, self._victims = real, victims

    def fileno(self) -> int:
        return self._real.fileno()

    def close(self) -> None:
        self._victims.append(os.open(os.devnull, os.O_RDONLY))
        self._real.close()

    def __getattr__(self, name):
        return getattr(self._real, name)


def _victimising_popen(monkeypatch, victims: list[int]) -> None:
    real = subprocess.Popen

    def popen(*args, **kwargs):
        child = real(*args, **kwargs)
        for name in ("stdin", "stdout", "stderr"):
            if getattr(child, name) is not None:
                setattr(child, name, _Victimising(getattr(child, name), victims))
        return child

    monkeypatch.setattr(spawn.subprocess, "Popen", popen)


def _open_fds() -> int:
    return len(os.listdir("/proc/self/fd"))


@posix
@pytest.mark.parametrize("loop", ["asyncio", "uvloop"])
def test_each_pipe_is_closed_once_and_never_closes_another_file(monkeypatch, loop):
    """Live 17-24 November: uvloop closed Popen's pipe in libuv and then the pipe object again, closing a file another
    thread had just opened; the engine aborted (SIGABRT) four times with no line in its log."""
    if not os.path.isdir("/proc/self/fd"):
        pytest.skip("counts the open descriptors through /proc")
    run = asyncio.run if loop == "asyncio" else pytest.importorskip("uvloop").run
    victims: list[int] = []
    _victimising_popen(monkeypatch, victims)

    async def scenario():
        before = _open_fds()
        for _ in range(3):
            child = await spawn.start(sys.executable, "-c", "import sys; sys.stdout.write(sys.stdin.read())",
                                      stdin=PIPE, stdout=PIPE, stderr=PIPE, **new_session_options())
            said = await child.communicate(b"hi")
            assert said == (b"hi", b"") and child.returncode == 0
        for _ in range(5):                                  # the transports' close callbacks
            await asyncio.sleep(0.01)
        return before, _open_fds()

    before, after = run(scenario())
    alive = []
    for fd in victims:
        try:
            os.fstat(fd)
            alive.append(fd)
            os.close(fd)
        except OSError:
            pass
    assert victims and alive == victims                     # no file of anyone else was closed
    if loop == "asyncio":                                   # (uvloop keeps a few descriptors of its own per worker)
        assert after == before + len(victims)               # and no pipe copy is left open


@posix
def test_the_loop_copy_is_closed_by_close_only_where_libuv_does_not():
    for close_here in (True, False):
        read_end, write_end = os.pipe()
        os.close(write_end)
        spawn._LoopPipe(read_end, close_here).close()
        try:
            os.fstat(read_end)
            still_open = True
            os.close(read_end)
        except OSError:
            still_open = False
        assert still_open is not close_here


def test_the_loop_that_closes_a_pipe_itself_is_told_apart():
    assert spawn.libuv_closes(asyncio.new_event_loop()) is False
    uvloop = pytest.importorskip("uvloop")
    loop = uvloop.new_event_loop()
    try:
        assert spawn.libuv_closes(loop) is True
    finally:
        loop.close()


def test_pipes_reach_the_event_loop_only_through_spawn():
    """A file object handed to uvloop's connect_*_pipe is closed twice (ONE CLOSE PER PIPE): spawn.py hands copies."""
    engine = Path(spawn.__file__).resolve().parents[2]
    pattern = re.compile(r"\bconnect_(read|write)_pipe\(")
    found = [str(path.relative_to(engine)) for path in engine.rglob("*.py")
             if path.name != "spawn.py" and pattern.search(path.read_text(encoding="utf-8", errors="ignore"))]
    assert found == []


@posix
@pytest.mark.parametrize("loop", ["asyncio", "uvloop"])
def test_the_exit_is_seen_through_a_pidfd_and_no_descriptor_is_left(loop):
    """PERF1 1 December: wait() is woken by the child's pidfd (the poll saw a 100 ms child end up to 50 ms late)."""
    try:
        os.close(spawn.pidfd_open(os.getpid()))
    except OSError:
        pytest.skip("no pidfd on this system: the poll stays")
    run = asyncio.run if loop == "asyncio" else pytest.importorskip("uvloop").run
    used = []

    async def scenario():
        real = spawn._exited

        async def counted(pid):
            used.append(await real(pid))
            return used[-1]
        spawn._exited = counted
        try:
            before = _open_fds() if os.path.isdir("/proc/self/fd") else 0
            child = await spawn.start(sys.executable, "-c", "import time; time.sleep(0.3)")
            waiting = asyncio.create_task(child.wait())
            await asyncio.sleep(0.05)
            waiting.cancel()                                  # a cancelled wait closes its pidfd too
            with pytest.raises(asyncio.CancelledError):
                await waiting
            code = await child.wait()
            for _ in range(3):
                await asyncio.sleep(0.01)
            return code, before, _open_fds() if before else 0
        finally:
            spawn._exited = real
    code, before, after = run(scenario())
    assert code == 0 and used == [True] and after <= before


@posix
def test_input_to_a_child_that_never_reads_it_is_no_error_and_limit_is_taken():
    async def scenario():
        deaf = await spawn.start(sys.executable, "-c", "import os; os.close(0)", stdin=PIPE, stdout=PIPE)
        out = await deaf.communicate(b"x" * (1 << 20))                 # more than a pipe holds: a broken pipe
        long = await spawn.start(sys.executable, "-c", "print('y' * 200000)", stdout=PIPE, limit=1 << 20)
        line = await long.stdout.readline()                            # over the 64 KiB default line limit
        await long.wait()
        return out, deaf.returncode, len(line)
    out, code, size = asyncio.run(scenario())
    assert out == (b"", None) and code == 0 and size == 200001
