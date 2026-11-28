"""
A child program started OFF the event loop, read by the loop (PERF1, 15 November).

Under uvloop asyncio.create_subprocess_exec forks the engine inside libuv, on the loop's own thread: copying the page
tables of a large process held the loop 17 ms at 0.3 GB and 58 ms at 2 GB (measured 15 November), 247-451 ms in the
engine log under load (cameras/ffmpeg.py, the self's look through a camera). subprocess.Popen in a worker thread
starts the child with vfork + exec while the loop goes on (its lag 0.4-0.6 ms at either size); its pipes are then read
on the loop as asyncio streams (bench/engine_micro spawn_child_thread / spawn_child_loop_fork).

  start()   the arguments of asyncio.create_subprocess_exec; an asyncio.subprocess.Process look-alike (pid,
            returncode, stdin / stdout / stderr, wait(), communicate(), kill(), terminate(), send_signal()). On
            Windows (the Proactor loop does not read an ordinary pipe; no fork there) it is create_subprocess_exec.
            A start cancelled while the thread spawns the child kills that child as soon as it exists.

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
import functools
import os
import subprocess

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
        delay = POLL_FIRST_S
        while (code := self._popen.poll()) is None:
            await asyncio.sleep(delay)
            delay = min(delay * 2, POLL_MAX_S)
        return code

    async def communicate(self, input: bytes | None = None) -> tuple[bytes | None, bytes | None]:
        if input is not None:
            if self.stdin is None:
                raise ValueError("communicate(input) needs stdin=PIPE")
            self.stdin.write(input)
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


async def _reader(loop: asyncio.AbstractEventLoop, pipe) -> asyncio.StreamReader:
    reader = asyncio.StreamReader(limit=STREAM_LIMIT, loop=loop)
    await loop.connect_read_pipe(lambda: asyncio.StreamReaderProtocol(reader, loop=loop), _handed(loop, pipe))
    return reader


async def _writer(loop: asyncio.AbstractEventLoop, pipe) -> asyncio.StreamWriter:
    transport, protocol = await loop.connect_write_pipe(lambda: asyncio.streams.FlowControlMixin(loop=loop),
                                                        _handed(loop, pipe))
    return asyncio.StreamWriter(transport, protocol, None, loop)


async def start(program, *args, stdin=None, stdout=None, stderr=None, **options):
    """asyncio.create_subprocess_exec(program, *args, ...), the child spawned in a worker thread (module docstring)."""
    if is_windows():
        return await asyncio.create_subprocess_exec(program, *args, stdin=stdin, stdout=stdout, stderr=stderr,
                                                    **options)
    loop = asyncio.get_running_loop()
    future = loop.run_in_executor(None, functools.partial(subprocess.Popen, [program, *args], stdin=stdin,
                                                          stdout=stdout, stderr=stderr, **options))
    try:
        popen = await asyncio.shield(future)
    except asyncio.CancelledError:
        future.add_done_callback(_orphan)
        raise
    try:
        streams = [None if pipe is None else await make(loop, pipe)
                   for pipe, make in ((popen.stdin, _writer), (popen.stdout, _reader), (popen.stderr, _reader))]
    except BaseException:
        _orphan(future)
        raise
    return Spawned(popen, *streams)


__all__ = ["Spawned", "libuv_closes", "start"]
