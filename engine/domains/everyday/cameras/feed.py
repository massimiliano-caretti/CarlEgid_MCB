"""
Authenticated camera streams opened in this process (I176): no URL with credentials ever goes on a command line.

An argument of a child process is readable by every local user (/proc/<pid>/cmdline, ps), so the old
"ffmpeg -i rtsp://user:password@host/stream" leaked the camera's password. prepare() takes an ffmpeg argument list
and, when its input is a URL with user info, swaps "[-rtsp_transport t] -i URL" for "-f nut -i pipe:0"; a Feed then
opens the stream here with PyAV (credentials only in this process's memory) and copies its packets, without
re-encoding, as NUT into ffmpeg's stdin. Everything after the input is still ffmpeg's (the JPEG frame, the clip
copied as the camera sends it, the grey motion frames, the MJPEG live view): same files, same formats. Sources
without credentials (a local file, a webcam device, an RTSP URL without user info) keep ffmpeg's own input.

    has_credentials(text)   a "scheme://user[:password]@" in a text
    prepare(args)           (argument list without credentials, Feed or None); refuses an argument list that would
                            still carry a credential
    Feed                    open_pipe() before the child starts (its read end is the child's stdin), start() once it
                            runs (the parent's copy of the read end is closed, the copying thread starts), finish()
                            to stop and wait for the thread: the PyAV containers are always closed (stop, the child's
                            end, a timeout, a cancellation of the caller). Its error text is masked (store.masked).
"""

from __future__ import annotations

import asyncio
import os
import re
import threading
import time

from engine.domains.everyday.cameras.store import masked

PIPE_INPUT = ["-f", "nut", "-i", "pipe:0"]
_CREDENTIALS = re.compile(r"[a-z][a-z0-9+.-]*://[^/@\s]+@", re.IGNORECASE)


class CredentialLeak(RuntimeError):
    """An argument list would still carry a credential on a command line: refused."""


def has_credentials(text: str) -> bool:
    return bool(_CREDENTIALS.search(str(text or "")))


def prepare(args: list[str]) -> tuple[list[str], "Feed | None"]:
    """The argument list for the child and the Feed of its input (None when the input carries no credential)."""
    args = [str(a) for a in args]
    feed = None
    for index, value in enumerate(args[:-1]):
        if value == "-i" and has_credentials(args[index + 1]):
            head, tail, transport = args[:index], args[index + 2:], "tcp"
            if "-rtsp_transport" in head:                           # an option of the input: PyAV takes it now
                at = head.index("-rtsp_transport")
                transport = head[at + 1] if at + 1 < len(head) else "tcp"
                del head[at:at + 2]
            feed = Feed(args[index + 1], transport)
            args = [*head, *PIPE_INPUT, *tail]
            break
    if any(has_credentials(a) for a in args):
        raise CredentialLeak("a camera credential would appear on a command line: refused")
    return args, feed


class _PipeWriter:
    """The write end of the pipe as the file object PyAV writes to (no seek: NUT streams to a pipe)."""

    def __init__(self, fd: int):
        self.fd = fd

    def write(self, data) -> int:
        view = memoryview(data)
        written = 0
        while written < len(view):
            written += os.write(self.fd, view[written:])
        return len(view)


class Feed:
    """One authenticated stream copied by a thread into the child's stdin (see the module notes)."""

    def __init__(self, url: str, transport: str = "tcp", timeout: float = 10.0):
        self._url = url
        self.transport = "udp" if transport == "udp" else "tcp"
        self.timeout = max(float(timeout), 1.0)
        self.error = ""
        self.closed = False                                  # both PyAV containers closed (or never opened)
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._read_fd: int | None = None
        self._write_fd: int | None = None

    def __repr__(self) -> str:                               # never the URL with its credentials
        return f"Feed({masked(self._url)!r}, {self.transport!r})"

    def open_pipe(self) -> int:
        """The read end, to pass as the child's stdin (both ends are non-inheritable: only dup2 gives it away)."""
        self._read_fd, self._write_fd = os.pipe()
        return self._read_fd

    def start(self) -> None:
        """The child holds its stdin now: the parent's read end is closed and the copy starts."""
        self._close_read()
        self._thread = threading.Thread(target=self._pump, name="camera-feed", daemon=True)
        self._thread.start()

    def abort(self) -> None:
        """The child did not start: both ends closed, no thread."""
        self._close_read()
        self._close_write()
        self.closed = True

    def stop(self) -> None:
        self._stop.set()

    async def finish(self, wait_s: float | None = None) -> None:
        """Stops the copy and waits (bounded) for the thread, which closes the PyAV containers. Never raises."""
        self.stop()
        self._close_read()
        thread = self._thread
        deadline = time.monotonic() + (self.timeout + 2.0 if wait_s is None else wait_s)
        while thread is not None and thread.is_alive() and time.monotonic() < deadline:
            await asyncio.sleep(0.02)
        if thread is None:
            self.abort()

    def _close_read(self) -> None:
        fd, self._read_fd = self._read_fd, None
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass

    def _close_write(self) -> None:
        fd, self._write_fd = self._write_fd, None
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass

    def _open_input(self):
        import av

        options = {"rtsp_transport": self.transport} if self._url.lower().startswith(("rtsp://", "rtsps://")) else {}
        return av.open(self._url, options=options, timeout=(self.timeout, self.timeout))

    def _pump(self) -> None:
        source = target = None
        try:
            try:
                source = self._open_input()
            except ImportError:
                self.error = "PyAV (python package 'av') is needed to open a camera stream with credentials"
                return
            import av

            target = av.open(_PipeWriter(self._write_fd), "w", format="nut", timeout=self.timeout)
            streams = {}
            for stream in source.streams:
                if stream.type in ("video", "audio"):
                    streams[stream.index] = target.add_stream_from_template(stream)
            if not streams:
                self.error = "the camera stream has no video or audio"
                return
            for packet in source.demux(*[s for s in source.streams if s.index in streams]):
                if self._stop.is_set():
                    break
                if packet.dts is None or packet.size == 0:
                    continue
                packet.stream = streams[packet.stream.index]
                target.mux(packet)
        except Exception as error:                          # the child ended (broken pipe) or the camera failed
            if not self._stop.is_set() and not isinstance(error, BrokenPipeError) and not self.error:
                self.error = masked(str(error)) or type(error).__name__    # reported only if the child fails
        finally:
            for container in (target, source):
                if container is not None:
                    try:
                        container.close()
                    except Exception:                       # a trailer to a closed pipe: nothing more to do
                        pass
            self._close_write()                              # EOF for the child
            self.closed = True
