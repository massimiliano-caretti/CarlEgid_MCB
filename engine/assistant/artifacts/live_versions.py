"""
New versions pushed to the viewers already open (docs/ARTIFACTS.md §7 "Live versions"): the store announces every
version it commits (a publish of the assistant, of the user, of a page, a restore) and every deletion; each open
viewer listens to its artifact through GET /api/artifacts/{id}/live (engine/api/routes/files/artifact_live.py), so
another tab, the artifacts page or an account the artifact is shared with learn of it at once.

    FEED.announce(artifact_id, version, author)     # from any thread (the store runs in worker threads)
    listener = FEED.listen(artifact_id)             # in the event loop of the stream; await listener.next(timeout)
    FEED.leave(listener)

In memory, per process: nothing is stored, a listener that falls behind keeps only the newest MAX_QUEUED notices
(the newest version is what matters), and a closed loop is skipped. interface.artifact_live_push off: the route
answers 404 and no viewer listens (announcing stays a few dictionary lookups).
"""

from __future__ import annotations

import asyncio
import threading
from collections import deque
from dataclasses import dataclass
from typing import Any

MAX_QUEUED = 8
MAX_LISTENERS = 64                   # per artifact: one more drops the oldest (a tab left open somewhere)


@dataclass(frozen=True)
class Notice:
    kind: str                        # "version" | "deleted"
    version: int = 0
    author: str = ""


class Listener:
    def __init__(self, artifact_id: str, loop: asyncio.AbstractEventLoop):
        self.artifact_id, self.loop = artifact_id, loop
        self.queue: deque[Notice] = deque(maxlen=MAX_QUEUED)
        self.wake = asyncio.Event()
        self.closed = False

    def _push(self, notice: Notice) -> None:            # in the listener's loop
        self.queue.append(notice)
        self.wake.set()

    async def next(self, timeout: float) -> Notice | None:
        """The next notice, or None after `timeout` seconds without one (a keep-alive is due)."""
        if not self.queue:
            self.wake.clear()
            try:
                await asyncio.wait_for(self.wake.wait(), timeout=timeout)
            except asyncio.TimeoutError:
                return None
        return self.queue.popleft() if self.queue else None


class VersionFeed:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._listeners: dict[str, list[Listener]] = {}

    def listen(self, artifact_id: str) -> Listener:
        listener = Listener(str(artifact_id), asyncio.get_running_loop())
        with self._lock:
            found = self._listeners.setdefault(listener.artifact_id, [])
            if len(found) >= MAX_LISTENERS:
                found.pop(0).closed = True
            found.append(listener)
        return listener

    def leave(self, listener: Listener) -> None:
        listener.closed = True
        with self._lock:
            found = self._listeners.get(listener.artifact_id, [])
            if listener in found:
                found.remove(listener)
            if not found:
                self._listeners.pop(listener.artifact_id, None)

    def count(self, artifact_id: str) -> int:
        with self._lock:
            return len(self._listeners.get(str(artifact_id), []))

    def announce(self, artifact_id: Any, version: int = 0, author: str = "", kind: str = "version") -> int:
        """Tells every listener of the artifact; the number told."""
        with self._lock:
            listeners = list(self._listeners.get(str(artifact_id), []))
        notice = Notice(kind, int(version or 0), str(author or "")[:20])
        told = 0
        for listener in listeners:
            if listener.closed:
                continue
            try:
                listener.loop.call_soon_threadsafe(listener._push, notice)
                told += 1
            except RuntimeError:                        # its loop is closed: the stream is gone
                listener.closed = True
        return told


FEED = VersionFeed()


def announce(artifact_id: Any, version: int, author: str = "") -> None:
    """A new version was committed (never raises: a viewer not told only misses the live update)."""
    try:
        FEED.announce(artifact_id, version, author)
    except Exception:                                   # noqa: BLE001 - display only, never fails a publish
        pass


def announce_deleted(artifact_id: Any) -> None:
    try:
        FEED.announce(artifact_id, 0, "", kind="deleted")
    except Exception:                                   # noqa: BLE001
        pass


__all__ = ["FEED", "Listener", "Notice", "VersionFeed", "announce", "announce_deleted"]
