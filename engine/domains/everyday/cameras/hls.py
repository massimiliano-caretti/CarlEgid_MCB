"""
Live sessions with an HLS output (I142): the browser plays a camera through a rolling HLS playlist that ffmpeg writes
into a temporary folder of the session's own; the engine serves those files to the owner only
(engine/api/routes/devices/security_cameras.py) and removes the folder when the session ends.

    LiveSession     one session: its id (random, unguessable), the camera's label, its source (rtsp / blink), its
                    folder (made by mkdtemp: readable only by this user), its ffmpeg and PyAV feed, its deadline
    LiveSessions    at most MAX_SESSIONS at once (the slot is taken before the first await, so starts at the same
                    moment never exceed it). A session ends at its deadline, when nobody read its playlist for
                    idle_s seconds, when ffmpeg ends (the camera stopped, Blink closed its live stream), on stop() or
                    when the engine stops; then ffmpeg is killed with its process group, the PyAV feed closed, the
                    source's own stop called (a Blink live stream) and the folder removed. Never raises on stop.
    file()          a playlist / segment of a running session, by a name that can only be one of its own files
    sweep()         folders left behind by an engine that did not stop cleanly, removed at the next start

Credentials: the input URL goes through ffmpeg.spawn, so a camera password never reaches ffmpeg's command line
(feed.py); the folder holds only the playlist and the video segments, never a URL.
"""

from __future__ import annotations

import asyncio
import atexit
import contextlib
import logging
import re
import secrets
import shutil
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable

from engine.domains.everyday.cameras import ffmpeg as ff

logger = logging.getLogger(__name__)

MAX_SESSIONS = 2
IDLE_S = 45.0                     # nobody read the playlist for this long: the page was closed
WATCH_S = 0.5                     # how often a session checks its deadline, its viewer and its ffmpeg
FOLDER_PREFIX = "hls_"
SEGMENT = re.compile(r"seg_\d{5}\.ts")

Stop = Callable[[], Awaitable[None]]
ArgsOf = Callable[[Path, float], list[str]]


class LiveSessionError(RuntimeError):
    pass


# --------------------------------------------------------------------------- #
# One session
# --------------------------------------------------------------------------- #

@dataclass
class LiveSession:
    id: str
    camera: str                                   # the camera's label shown to the owner
    source: str                                   # rtsp | blink
    folder: Path
    deadline: float                               # time.monotonic() at which it ends
    last_read: float
    process: Any = None
    feed: Any = None
    on_stop: list[Stop] = field(default_factory=list)
    watcher: asyncio.Task | None = None
    ended: str = ""                               # why it ended ("" while it runs)

    @property
    def playlist(self) -> Path:
        return self.folder / ff.HLS_PLAYLIST

    def seconds_left(self) -> int:
        return max(0, int(self.deadline - time.monotonic()))

    def touch(self) -> None:
        self.last_read = time.monotonic()

    def public(self) -> dict[str, Any]:
        return {"id": self.id, "camera": self.camera, "source": self.source, "seconds_left": self.seconds_left(),
                "ready": self.playlist.exists()}


# --------------------------------------------------------------------------- #
# The sessions of this engine
# --------------------------------------------------------------------------- #

class LiveSessions:
    def __init__(self, limit: int = MAX_SESSIONS):
        self.limit = limit
        self.sessions: dict[str, LiveSession] = {}

    def running(self) -> list[LiveSession]:
        return list(self.sessions.values())

    def get(self, session_id: str) -> LiveSession | None:
        return self.sessions.get(str(session_id or ""))

    def has_room(self) -> bool:
        return len(self.sessions) < self.limit

    async def start(self, root: Path, camera: str, source: str, seconds: float, args_of: ArgsOf,
                    on_stop: tuple[Stop, ...] = (), idle_s: float = IDLE_S) -> LiveSession:
        """
        A new session: its folder under `root`, ffmpeg started with args_of(folder, seconds). The source's own
        stops (on_stop) are run when it ends, also when it cannot start (then LiveSessionError).
        """
        if not self.has_room():
            await _run_stops(on_stop)
            raise LiveSessionError(f"at most {self.limit} live sessions at once: stop one first")
        now = time.monotonic()
        seconds = max(float(seconds), 1.0)
        session = LiveSession(secrets.token_urlsafe(16), camera, source, Path("."), now + seconds, now,
                              on_stop=list(on_stop))
        self.sessions[session.id] = session                 # the slot, before the first await
        try:
            root.mkdir(parents=True, exist_ok=True)
            session.folder = Path(tempfile.mkdtemp(prefix=FOLDER_PREFIX, dir=root))
            _FOLDERS.add(session.folder)
            session.process, session.feed = await ff.spawn(args_of(session.folder, seconds),
                                                           stdout=asyncio.subprocess.DEVNULL,
                                                           stderr=asyncio.subprocess.DEVNULL)
        except BaseException as error:
            await asyncio.shield(self._end(session, "ffmpeg did not start"))
            if isinstance(error, (OSError, ff.FfmpegError)):
                raise LiveSessionError(f"ffmpeg did not start: {error}") from None
            raise
        _PROCESSES[session.id] = session.process
        session.watcher = asyncio.create_task(self._watch(session, max(float(idle_s), 1.0)))
        return session

    async def wait_ready(self, session: LiveSession, timeout: float) -> bool:
        """Waits (bounded) for the first playlist; False when the session ended or none came in time."""
        deadline = time.monotonic() + max(float(timeout), 0.0)
        while not session.ended and not session.playlist.exists():
            if time.monotonic() >= deadline:
                return False
            await asyncio.sleep(0.1)
        return not session.ended

    def file(self, session_id: str, name: str) -> Path | None:
        """The playlist or a segment of a running session (any other name: None); reading it counts as watching."""
        session = self.get(session_id)
        if session is None or session.ended or not (name == ff.HLS_PLAYLIST or SEGMENT.fullmatch(str(name))):
            return None
        session.touch()
        path = session.folder / name
        return path if path.is_file() else None

    async def stop(self, session_id: str, reason: str = "stopped") -> bool:
        session = self.get(session_id)
        if session is None:
            return False
        await self._end(session, reason)
        return True

    async def stop_all(self, reason: str = "the engine stops") -> None:
        for session in self.running():
            await self._end(session, reason)

    # ------------------------------------------------------------------ the end of a session

    async def _watch(self, session: LiveSession, idle_s: float) -> None:
        reason = "stopped"
        try:
            while True:
                await asyncio.sleep(WATCH_S)
                now = time.monotonic()
                if session.process is not None and session.process.returncode is not None:
                    reason = "the stream ended"
                    break
                if now >= session.deadline:
                    reason = "time limit"
                    break
                if now - session.last_read > idle_s:
                    reason = "nobody watching"
                    break
        finally:
            session.watcher = None                          # its own end: never cancelled by _end
            await asyncio.shield(self._end(session, reason))

    async def _end(self, session: LiveSession, reason: str) -> None:
        if session.ended:
            return
        session.ended = reason
        self.sessions.pop(session.id, None)
        _PROCESSES.pop(session.id, None)
        watcher, session.watcher = session.watcher, None
        if watcher is not None and watcher is not asyncio.current_task():
            watcher.cancel()
        if session.process is not None:
            from engine.core.platform.processes import terminate_process_group
            await terminate_process_group(session.process, wait_s=5.0)
        if session.feed is not None:
            await session.feed.finish()
        await _run_stops(session.on_stop)
        _remove(session.folder)
        logger.info("camera live session of %s ended: %s", session.camera, reason)


async def _run_stops(stops) -> None:
    for stop in stops:
        try:
            await stop()
        except Exception as error:                          # a source that fails to stop never blocks the cleanup
            logger.warning("camera live source did not stop cleanly: %s", type(error).__name__)


# --------------------------------------------------------------------------- #
# Folders: removed at the end, at exit, and those an earlier run left behind
# --------------------------------------------------------------------------- #

_FOLDERS: set[Path] = set()
_PROCESSES: dict[str, Any] = {}


def _remove(folder: Path) -> None:
    _FOLDERS.discard(folder)
    if folder.name.startswith(FOLDER_PREFIX):              # only a session folder made by mkdtemp here
        shutil.rmtree(folder, ignore_errors=True)


def sweep(root: Path) -> int:
    """Removes the session folders under `root` that no running session owns (left by an unclean stop)."""
    removed = 0
    with contextlib.suppress(OSError):
        for folder in Path(root).glob(FOLDER_PREFIX + "*"):
            if folder.is_dir() and folder not in _FOLDERS:
                shutil.rmtree(folder, ignore_errors=True)
                removed += 1
    return removed


@atexit.register
def _at_exit() -> None:
    """The engine exits without its loop's cleanup: no ffmpeg outlives it, no folder stays."""
    from engine.core.platform.os_support import kill_tree

    for process in list(_PROCESSES.values()):
        with contextlib.suppress(Exception):
            if process.returncode is None:
                kill_tree(process.pid)
    for folder in list(_FOLDERS):
        _remove(folder)


SESSIONS = LiveSessions()
