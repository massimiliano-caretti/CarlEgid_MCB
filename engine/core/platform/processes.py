"""
Cancellable external programs run from worker threads (the domain tools: ffmpeg, aerodynamic solvers, archive
programs, renderers...).

Those tools do their work in a synchronous helper run with asyncio.to_thread, and the helper starts programs with
subprocess.run. Cancelling the awaiting task (the user pressed Stop) does not stop a thread: the program kept
running, sometimes for hours, holding CPU / GPU. This module closes that gap:

  ProcessScope   a context manager the async side opens around the work (the agent loop opens one around every
                 tool call). It is stored in a context variable, which asyncio.to_thread copies into the worker
                 thread, so every program the helper starts through run() / tracked() registers in it. Leaving the
                 scope by cancellation (or with programs of an abandoned thread still alive) kills those programs'
                 whole process trees, and any later start in that scope is refused (ProcessCancelled), so the
                 helper does not go on with its next step.
  run()          a drop-in for subprocess.run(...): the program starts in its own process group (POSIX session,
                 Windows CREATE_NEW_PROCESS_GROUP), a timeout or a cancellation kills the whole tree
                 (engine/core/os_support.kill_tree: killpg / taskkill /T /F), the output read so far is kept
                 (subprocess.TimeoutExpired carries it), and each stream keeps at most max_output_bytes (head and
                 tail, the middle replaced by a marker).
  tracked()      registers a Popen the caller manages itself (archive extraction watched for its size).

Async code that starts programs directly uses engine/tools/code/execution.run_process, which already kills the tree on
timeout and cancellation; code with its own asyncio subprocess (the cameras' ffmpeg, the self's senses) starts it in
its own session (new_session_options) and ends it with terminate_process_group() on a timeout or a cancellation
(shielded, then the cancellation re-raised).
"""

from __future__ import annotations

import asyncio
import contextvars
import logging
import subprocess
import threading
from contextlib import contextmanager
from typing import Any, Iterator, Sequence

from engine.core.platform.os_support import is_windows, kill_tree, new_session_options

logger = logging.getLogger(__name__)

DEFAULT_MAX_OUTPUT_BYTES = 32 * 1024 * 1024    # per stream: far beyond any listing or JSON report, bounded memory
READ_CHUNK = 64 * 1024
OMITTED_MARKER = b"\n[... %d bytes of output omitted ...]\n"

_current_scope: contextvars.ContextVar["ProcessScope | None"] = contextvars.ContextVar("process_scope", default=None)


class ProcessCancelled(subprocess.SubprocessError):
    """The work was cancelled (Stop): the program was killed, or not started at all."""


def _kill(process: subprocess.Popen) -> None:
    """Kills the process tree (never raises; the process may already be gone)."""
    if process.poll() is not None:
        return
    try:
        kill_tree(process.pid)                       # the process group on POSIX, taskkill /T /F on Windows
    except (ProcessLookupError, PermissionError, OSError):
        try:
            process.kill()
        except OSError:
            pass


async def terminate_process_group(process: "asyncio.subprocess.Process", wait_s: float = 10.0) -> None:
    """
    Kills an asyncio child and all its children, then waits for it to end (no zombies). The process group on POSIX
    (the child was started with new_session_options()), taskkill /T /F on Windows; when the group cannot be signalled
    (already gone, or a child started without its own session) the child itself is killed. Never raises.
    """
    try:
        kill_tree(process.pid)                       # the process group on POSIX, taskkill /T /F on Windows
    except (ProcessLookupError, PermissionError, OSError):
        try:
            process.kill()
        except (ProcessLookupError, OSError):
            pass
    try:
        await asyncio.wait_for(process.wait(), timeout=wait_s)
    except asyncio.TimeoutError:
        pass


async def communicate(process: "asyncio.subprocess.Process", input: bytes | None = None,
                      timeout: float | None = None) -> tuple[bytes | None, bytes | None]:
    """
    process.communicate() that never leaves the child running (I218 P1-1): on the time limit (TimeoutError, raised)
    and on a cancellation (the turn stopped; re-raised) the child and its children are killed and reaped first.
    """
    try:
        return await asyncio.wait_for(process.communicate(input), timeout)
    except BaseException:
        if process.returncode is None:
            await asyncio.shield(terminate_process_group(process))
        raise


class ProcessScope:
    """The programs started (through run() / tracked()) by the work of one task: killed when it is cancelled."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._processes: set[subprocess.Popen] = set()
        self.cancelled = False
        self._token: contextvars.Token | None = None

    # -- registration (worker threads) ------------------------------------------------------------------------- #

    def register(self, process: subprocess.Popen) -> None:
        """Adds a started program; one started after the cancellation is killed at once (ProcessCancelled)."""
        with self._lock:
            if not self.cancelled:
                self._processes.add(process)
                return
        _kill(process)
        raise ProcessCancelled("the task was stopped: program not run")

    def unregister(self, process: subprocess.Popen) -> None:
        with self._lock:
            self._processes.discard(process)

    def check(self) -> None:
        """Raises ProcessCancelled when the scope was cancelled (called before starting a program)."""
        if self.cancelled:
            raise ProcessCancelled("the task was stopped: program not run")

    # -- ending (the async side) ------------------------------------------------------------------------------- #

    def kill_all(self, cancel: bool = True) -> int:
        """Kills every registered program tree (and refuses new ones when cancel); returns how many were alive."""
        with self._lock:
            if cancel:
                self.cancelled = True
            processes = [process for process in self._processes if process.poll() is None]
            self._processes.clear()
        if not processes:
            return 0
        if is_windows():                             # taskkill is a program itself: never block the event loop
            threading.Thread(target=lambda: [_kill(p) for p in processes], daemon=True).start()
        else:
            for process in processes:
                _kill(process)
        return len(processes)

    def __enter__(self) -> "ProcessScope":
        self._token = _current_scope.set(self)
        return self

    def __exit__(self, kind, value, traceback) -> None:
        try:
            # Cancelled (Stop, a timeout of the caller...): every program of the work ends now. A normal exit with
            # programs still alive means a worker thread was abandoned: they belong to nobody any more.
            # (asyncio.CancelledError is a BaseException, not an Exception)
            killed = self.kill_all(cancel=kind is not None and not issubclass(kind, Exception))
            if killed:
                logger.info("Stopped %d external program(s) of an ended task", killed)
        finally:
            if self._token is not None:
                _current_scope.reset(self._token)
                self._token = None


def current_scope() -> ProcessScope | None:
    return _current_scope.get()


def check_cancelled() -> None:
    """Raises ProcessCancelled when the current scope was cancelled (a program it watched was killed by Stop)."""
    scope = _current_scope.get()
    if scope is not None:
        scope.check()


@contextmanager
def tracked(process: subprocess.Popen) -> Iterator[subprocess.Popen]:
    """Registers a Popen managed by the caller in the current scope for the duration of the block."""
    scope = _current_scope.get()
    if scope is not None:
        scope.register(process)
    try:
        yield process
    finally:
        if scope is not None:
            scope.unregister(process)


class _CappedBuffer:
    """At most `limit` bytes of a stream: the head and the tail, the middle counted."""

    def __init__(self, limit: int) -> None:
        self._half = max(1, limit // 2)
        self._head = bytearray()
        self._tail = bytearray()
        self.omitted = 0

    def add(self, chunk: bytes) -> None:
        room = self._half - len(self._head)
        if room > 0:
            self._head += chunk[:room]
            chunk = chunk[room:]
        if not chunk:
            return
        self._tail += chunk
        excess = len(self._tail) - self._half
        if excess > 0:
            del self._tail[:excess]
            self.omitted += excess

    def value(self) -> bytes:
        if not self.omitted:
            return bytes(self._head + self._tail)
        return bytes(self._head) + OMITTED_MARKER % self.omitted + bytes(self._tail)


def _reader(stream, buffer: _CappedBuffer) -> threading.Thread:
    def pump() -> None:
        try:
            while True:
                chunk = stream.read1(READ_CHUNK) if hasattr(stream, "read1") else stream.read(READ_CHUNK)
                if not chunk:
                    break
                buffer.add(chunk)
        except (OSError, ValueError):
            pass
        finally:
            try:
                stream.close()
            except OSError:
                pass
    thread = threading.Thread(target=pump, daemon=True)
    thread.start()
    return thread


def _writer(stream, data: bytes) -> threading.Thread:
    def feed() -> None:
        try:
            stream.write(data)
        except (OSError, ValueError):                # the program closed its input early (or was killed)
            pass
        finally:
            try:
                stream.close()
            except OSError:
                pass
    thread = threading.Thread(target=feed, daemon=True)
    thread.start()
    return thread


def _decoded(data: bytes | None, text: bool, encoding: str | None, errors: str | None):
    if data is None or not text:
        return data
    import locale

    value = data.decode(encoding or locale.getpreferredencoding(False), errors or "replace")
    return value.replace("\r\n", "\n").replace("\r", "\n")       # universal newlines, as subprocess.run(text=True)


def run(command: Sequence[str] | str, *, timeout: float | None = None, input: bytes | str | None = None,
        capture_output: bool = False, stdout: Any = None, stderr: Any = None, stdin: Any = None,
        cwd: Any = None, env: dict[str, str] | None = None, text: bool | None = None, encoding: str | None = None,
        errors: str | None = None, check: bool = False, shell: bool = False,
        max_output_bytes: int = DEFAULT_MAX_OUTPUT_BYTES, **popen_options: Any) -> subprocess.CompletedProcess:
    """
    subprocess.run with the whole process tree killed on timeout and on cancellation of the current ProcessScope.
    Same arguments and results (CompletedProcess; subprocess.TimeoutExpired with the partial output;
    CalledProcessError with check=True); text output is decoded with errors="replace" unless `errors` says otherwise
    (a cut stream must not raise). Raises ProcessCancelled when the scope was cancelled.
    """
    scope = _current_scope.get()
    if scope is not None:
        scope.check()
    text_mode = bool(text or encoding or errors or popen_options.pop("universal_newlines", False))
    if capture_output:
        if stdout is not None or stderr is not None:
            raise ValueError("stdout and stderr arguments may not be used with capture_output")
        stdout = stderr = subprocess.PIPE
    if input is not None:
        if stdin is not None:
            raise ValueError("stdin and input arguments may not both be used")
        stdin = subprocess.PIPE
        if isinstance(input, str):
            import locale
            input = input.encode(encoding or locale.getpreferredencoding(False), errors or "strict")
    process = subprocess.Popen(command, stdin=stdin, stdout=stdout, stderr=stderr, cwd=cwd, env=env, shell=shell,
                               **{**new_session_options(), **popen_options})
    buffers: dict[str, _CappedBuffer] = {}
    threads: list[threading.Thread] = []
    for name, stream in (("stdout", process.stdout), ("stderr", process.stderr)):
        if stream is not None:
            buffers[name] = _CappedBuffer(max_output_bytes)
            threads.append(_reader(stream, buffers[name]))
    if input is not None and process.stdin is not None:
        threads.append(_writer(process.stdin, input))
    timed_out = False
    with tracked(process):
        try:
            process.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            _kill(process)
            process.wait()
        except BaseException:                        # KeyboardInterrupt in a script: never leave the tree behind
            _kill(process)
            process.wait()
            raise
    for thread in threads:
        thread.join(timeout=5)                       # a grandchild holding the pipe open must not hang the caller
    out = _decoded(buffers["stdout"].value(), text_mode, encoding, errors) if "stdout" in buffers else None
    err = _decoded(buffers["stderr"].value(), text_mode, encoding, errors) if "stderr" in buffers else None
    if timed_out:
        raise subprocess.TimeoutExpired(command, timeout, output=out, stderr=err)
    if scope is not None and scope.cancelled:
        raise ProcessCancelled("the task was stopped: program killed")
    if check and process.returncode != 0:
        raise subprocess.CalledProcessError(process.returncode, command, output=out, stderr=err)
    return subprocess.CompletedProcess(command, process.returncode, out, err)
