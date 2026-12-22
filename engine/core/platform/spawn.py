"""
A child program started OFF the event loop, read by the loop (PERF1, 15 November).

Under uvloop asyncio.create_subprocess_exec forks the engine inside libuv, on the loop's own thread: copying the page
tables of a large process held the loop 17 ms at 0.3 GB and 58 ms at 2 GB (measured 15 November), 247-451 ms in the
engine log under load (cameras/ffmpeg.py, a look through a camera). subprocess.Popen in a worker thread
starts the child with vfork + exec while the loop goes on (its lag 0.4-0.6 ms at either size); its pipes are then read
on the loop as asyncio streams (bench/engine_micro spawn_child_thread / spawn_child_loop_fork).

  start()   the arguments of asyncio.create_subprocess_exec; an asyncio.subprocess.Process look-alike (pid,
            returncode, stdin / stdout / stderr, wait(), communicate(), kill(), terminate(), send_signal()). On
            Windows (the Proactor loop does not read an ordinary pipe; no fork there) it is create_subprocess_exec.
            A start cancelled while the thread spawns the child kills that child as soon as it exists.
            `limit` (a stream's buffer, like asyncio's) is taken too.
  start_shell()  the same for asyncio.create_subprocess_shell (Popen shell=True in the thread).

Every engine child goes through here: tests/unit/core/platform/test_no_loop_fork.py fails on a new
asyncio.create_subprocess_* call, or a subprocess.run / Popen made directly in an async function, outside it.

THE EXIT, SEEN AT ONCE (PERF1, 1 December). wait() watches a pidfd of the child (Linux 5.3+): the loop wakes when it
exits, like asyncio's own child watcher, instead of polling (2 ms, then doubling up to 50 ms: a command that ran 100 ms
was seen ended up to 50 ms late). Where there is no pidfd (macOS, an old kernel) the poll stays.

ONE CLOSE PER PIPE (FD1, 24 November). uvloop's transport closes a pipe's descriptor in libuv, then closes the file
object it was given as well: a second close of the same number, which by then can be a file, socket or pipe another
thread has just opened (the lowest free number is reused at once). Popen's own pipe objects did that from 15 to 24
November: four silent SIGABRTs of the engine (apport: signal 6, nothing in engine.log, libuv aborting on a
descriptor closed under it) and stray "Bad file descriptor" errors in unrelated threads (psutil, a settings file).
The loop now gets its own copy of each descriptor (os.dup) behind a _LoopPipe, Popen's object is closed here at
once, and the copy is closed exactly once: by libuv under uvloop, by the transport's close() under asyncio.
"""

from __future__ import annotations

import asyncio
import contextlib
import functools
import os
import subprocess
import sys

from engine.core.platform.os_support import is_windows, kill_tree

POLL_FIRST_S, POLL_MAX_S = 0.002, 0.05            # wait(): the exit polled, a short first look, then at most 20 Hz
STREAM_LIMIT = 2 ** 16                             # asyncio's own default buffer limit of a stream


class Spawned:
    """The child of start(): what the async callers of asyncio.subprocess.Process use."""

    def __init__(self, popen: subprocess.Popen, stdin=None, stdout=None, stderr=None):
        self._popen = popen
        self.pid = popen.pid
        self.stdin, self.stdout, self.stderr = stdin, stdout, stderr

    @property
    def returncode(self) -> int | None:
        return self._popen.poll()

    async def wait(self) -> int:
        if (code := self._popen.poll()) is not None:
            return code
        if await _exited(self.pid) and (code := self._popen.poll()) is not None:
            return code
        delay = POLL_FIRST_S                     # no pidfd here: the exit is polled
        while (code := self._popen.poll()) is None:
            await asyncio.sleep(delay)
            delay = min(delay * 2, POLL_MAX_S)
        return code

    async def communicate(self, input: bytes | None = None) -> tuple[bytes | None, bytes | None]:
        if input is not None:
            if self.stdin is None:
                raise ValueError("communicate(input) needs stdin=PIPE")
            with contextlib.suppress(BrokenPipeError, ConnectionResetError):     # as asyncio's: a child that
                self.stdin.write(input)                                        # exits without reading its input
                await self.stdin.drain()
        if self.stdin is not None:
            self.stdin.close()

        async def read(stream):
            return None if stream is None else await stream.read()
        out, err = await asyncio.gather(read(self.stdout), read(self.stderr))
        await self.wait()
        return out, err

    def send_signal(self, signal: int) -> None:
        self._popen.send_signal(signal)

    def terminate(self) -> None:
        self._popen.terminate()

    def kill(self) -> None:
        self._popen.kill()


SYS_PIDFD_OPEN = 434                               # the same number on every Linux architecture (since 5.3)
_libc: list = []


def pidfd_open(pid: int) -> int:
    """os.pidfd_open, or the system call itself where Python was built without it (conda's Python 3.12: measured);
    OSError where there is none (not Linux, a kernel before 5.3, a child already reaped)."""
    if hasattr(os, "pidfd_open"):
        return os.pidfd_open(pid)
    if not sys.platform.startswith("linux"):
        raise OSError("no pidfd here")
    import ctypes

    if not _libc:
        _libc.append(ctypes.CDLL(None, use_errno=True))
    fd = _libc[0].syscall(ctypes.c_long(SYS_PIDFD_OPEN), ctypes.c_int(pid), ctypes.c_uint(0))
    if fd < 0:
        number = ctypes.get_errno()
        raise OSError(number, os.strerror(number))
    return fd


async def _exited(pid: int) -> bool:
    """Waits until the child `pid` has exited, woken by its pidfd (True); False where no pidfd can be had."""
    try:
        fd = pidfd_open(pid)
    except (AttributeError, OSError):            # not Linux, a kernel before 5.3, or the child already reaped
        return False
    loop = asyncio.get_running_loop()
    ended = loop.create_future()
    try:
        loop.add_reader(fd, lambda: ended.done() or ended.set_result(True))
    except (NotImplementedError, OSError, ValueError):
        os.close(fd)
        return False
    try:
        return await ended
    finally:
        loop.remove_reader(fd)
        os.close(fd)


def _orphan(future: asyncio.Future) -> None:
    """The start was cancelled while the thread spawned the child: the child is ended and reaped, never left."""
    if future.cancelled() or future.exception() is not None:
        return
    popen = future.result()
    try:
        kill_tree(popen.pid)
    except (ProcessLookupError, PermissionError, OSError):
        popen.kill()
    popen.wait()


def libuv_closes(loop: asyncio.AbstractEventLoop) -> bool:
    """uvloop closes a pipe's descriptor itself before it closes the object it was handed (ONE CLOSE PER PIPE)."""
    return type(loop).__module__.partition(".")[0] == "uvloop"


class _LoopPipe:
    """A copy of one pipe end, owned by the loop's transport alone: close() closes it only where libuv does not."""

    def __init__(self, fd: int, close_here: bool):
        self._fd, self._close_here = fd, close_here

    def fileno(self) -> int:
        return self._fd

    def close(self) -> None:
        fd, self._fd = self._fd, -1
        if self._close_here and fd >= 0:
            os.close(fd)


def _handed(loop: asyncio.AbstractEventLoop, pipe) -> _LoopPipe:
    """The loop's own copy of a Popen pipe; Popen's object is closed now, by its owner, once."""
    copy = os.dup(pipe.fileno())
    pipe.close()
    return _LoopPipe(copy, close_here=not libuv_closes(loop))


async def _reader(loop: asyncio.AbstractEventLoop, pipe, limit: int = STREAM_LIMIT) -> asyncio.StreamReader:
    reader = asyncio.StreamReader(limit=limit, loop=loop)
    await loop.connect_read_pipe(lambda: asyncio.StreamReaderProtocol(reader, loop=loop), _handed(loop, pipe))
    return reader


async def _writer(loop: asyncio.AbstractEventLoop, pipe, limit: int = STREAM_LIMIT) -> asyncio.StreamWriter:
    transport, protocol = await loop.connect_write_pipe(lambda: asyncio.streams.FlowControlMixin(loop=loop),
                                                        _handed(loop, pipe))
    return asyncio.StreamWriter(transport, protocol, None, loop)


async def start(program, *args, stdin=None, stdout=None, stderr=None, limit: int | None = None, **options):
    """asyncio.create_subprocess_exec(program, *args, ...), the child spawned in a worker thread (module docstring)."""
    sides = sys.modules.get("engine.tools.desktop.sides")   # DESK-16: the desktop agent's side starts no program
    if sides is not None:
        sides.check_command(program)
    if is_windows():
        extra = {} if limit is None else {"limit": limit}
        return await asyncio.create_subprocess_exec(program, *args, stdin=stdin, stdout=stdout, stderr=stderr,
                                                    **extra, **options)
    loop = asyncio.get_running_loop()
    future = loop.run_in_executor(None, functools.partial(subprocess.Popen, [program, *args], stdin=stdin,
                                                          stdout=stdout, stderr=stderr, **options))
    try:
        popen = await asyncio.shield(future)
    except asyncio.CancelledError:
        future.add_done_callback(_orphan)
        raise
    try:
        streams = [None if pipe is None else await make(loop, pipe, limit or STREAM_LIMIT)
                   for pipe, make in ((popen.stdin, _writer), (popen.stdout, _reader), (popen.stderr, _reader))]
    except BaseException:
        _orphan(future)
        raise
    return Spawned(popen, *streams)


async def start_shell(command: str, *, stdin=None, stdout=None, stderr=None, limit: int | None = None, **options):
    """asyncio.create_subprocess_shell(command, ...), the child spawned in a worker thread: Popen(shell=True) runs
    [/bin/sh or `executable`, "-c", command] as asyncio's does. On Windows asyncio's own shell start."""
    sides = sys.modules.get("engine.tools.desktop.sides")
    if sides is not None:
        sides.check_command(command)
    if is_windows():
        extra = {} if limit is None else {"limit": limit}
        return await asyncio.create_subprocess_shell(command, stdin=stdin, stdout=stdout, stderr=stderr,
                                                     **extra, **options)
    return await start(command, shell=True, stdin=stdin, stdout=stdout, stderr=stderr, limit=limit, **options)


__all__ = ["Spawned", "libuv_closes", "start", "start_shell"]
