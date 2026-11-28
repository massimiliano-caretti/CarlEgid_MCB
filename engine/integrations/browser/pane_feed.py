"""
The browser pane's feed (UNS-26): what the browser of one chat does, for the pane beside the chat
(interface/js/components/browser_pane.js). Imported on the first recorded step of a browser session or the first time
the pane opens; nothing of it at start-up.

  steps     every step of the chat's browser (the agent's actions, the user's own from the pane, and the user's own
            browser driven through the extension), the newest MAX_STEPS, each with the picture taken after it
  pictures  after a step: one JPEG of the page (backend.BrowserPage.frame), at most one every STEP_FRAME_S (steps
            that come together share the newest picture); while a pane watches: Chromium's own pictures on every
            repaint (BrowserPage.live, nothing while the page is still), passed on at most one every LIVE_FRAME_S, the
            last one always (a trailing timer). Kept in memory only, within MAX_FRAME_BYTES per chat: never a file,
            so a temporary chat leaves nothing behind
  listeners one per open pane stream (pane_stream.py): the step lines queue up, the pictures are conflated (a slow
            pane gets only the newest one, never a backlog)
  closed    the chat's browser closed (idle, closed, chat deleted, engine stop): its steps and pictures go at once
  held      a page the user took over goes back to CarlEgid when no pane watches it for HOLD_GRACE_S

The feed only reads the page and takes pictures; acting on it is the tool's (engine/tools/web/browser.py) or, for the
user, pane_actions.py's.
"""

from __future__ import annotations

import asyncio
import base64
import logging
import time
from collections import OrderedDict
from dataclasses import asdict, dataclass
from typing import Any

logger = logging.getLogger(__name__)

MAX_STEPS = 40
MAX_FRAME_BYTES = 6 * 1024 * 1024        # the pictures of one chat's steps (the oldest lose theirs first)
STEP_FRAME_S = 0.4
LIVE_FRAME_S = 0.5
STEP_QUALITY = 60
STEP_WIDTH = 960
MAX_PENDING = 100                        # step lines waiting for one slow listener
MAX_FEEDS = 16                           # chats with a feed at once (the least recently used one goes)
HOLD_GRACE_S = 120.0                     # a held page with no pane open goes back to CarlEgid after this
SOURCES = {"agent": "agent", "user": "user", "user_browser": "user_browser"}


@dataclass
class Step:
    n: int
    at: float
    text: str
    by: str                               # agent | user | user_browser
    url: str = ""
    title: str = ""
    frame: int | None = None

    def view(self) -> dict:
        return asdict(self)


class Listener:
    """One open pane stream: its pending step lines and the newest picture."""

    def __init__(self) -> None:
        self.events: list[tuple[str, dict]] = []
        self.frame: dict | None = None
        self.wake = asyncio.Event()

    def push(self, kind: str, data: dict) -> None:
        self.events.append((kind, data))
        del self.events[:-MAX_PENDING]
        self.wake.set()

    def offer(self, frame: dict) -> None:
        self.frame = frame
        self.wake.set()

    def take(self) -> tuple[list[tuple[str, dict]], dict | None]:
        events, frame = self.events, self.frame
        self.events, self.frame = [], None
        self.wake.clear()
        return events, frame


class Feed:
    def __init__(self, conversation_id: str) -> None:
        self.conversation_id = conversation_id
        self.steps: list[Step] = []
        self.frames: OrderedDict[int, bytes] = OrderedDict()
        self.current: dict | None = None              # the newest picture's view (id, url, title, at, step)
        self.page = {"url": "", "title": ""}           # the page last seen (live pictures carry no address)
        self.listeners: set[Listener] = set()
        self.session: Any = None
        self._count = 0
        self._frame_ids = 0
        self._capture: asyncio.Task | None = None
        self._last_step_frame = 0.0
        self._live_stop = None
        self._live_target: Any = None
        self._live_last = 0.0
        self._live_pending: bytes | None = None
        self._live_timer: asyncio.TimerHandle | None = None

    # ------------------------------------------------------------------ steps
    def add_step(self, session: Any, text: str, by: str) -> Step:
        if getattr(session, "kind", "agent") == "agent":
            self.session = session                     # the pictures come from CarlEgid's own browser only
        self._count += 1
        snapshot = getattr(session, "snapshot", None)
        step = Step(self._count, time.time(), str(text)[:300], SOURCES.get(by, "agent"),
                    getattr(snapshot, "url", "") or "", getattr(snapshot, "title", "") or "")
        self.steps.append(step)
        for gone in self.steps[:-MAX_STEPS]:
            if gone.frame is not None:
                self.frames.pop(gone.frame, None)
        del self.steps[:-MAX_STEPS]
        self._publish("step", step.view())
        self._schedule_capture()
        return step

    # ------------------------------------------------------------------ pictures
    def _schedule_capture(self) -> None:
        if self._capture is not None and not self._capture.done():
            return                                     # the pending one takes the newest step's picture
        try:
            self._capture = asyncio.get_running_loop().create_task(self._take_step_frame())
        except RuntimeError:
            self._capture = None                       # no event loop (a synchronous caller): no picture

    async def _take_step_frame(self) -> None:
        wait = STEP_FRAME_S - (time.monotonic() - self._last_step_frame)
        await asyncio.sleep(max(0.05, wait))           # the tool's own snapshot after the action goes first
        session = self.session
        page = getattr(session, "page", None)
        if page is None or not self.steps:
            return
        try:
            image = await page.frame(STEP_QUALITY, STEP_WIDTH)
        except Exception as exc:                       # a page closing or navigating: the next step tries again
            logger.debug("Browser pane picture not taken: %s", exc)
            image = None
        self._last_step_frame = time.monotonic()
        if not image or _FEEDS.get(self.conversation_id) is not self:
            return
        step = self.steps[-1]
        snapshot = getattr(session, "snapshot", None)
        step.url = await _url(page) or step.url
        if getattr(snapshot, "url", "") == step.url and getattr(snapshot, "title", ""):
            step.title = snapshot.title                # the tool's snapshot after the action, when it is of this page
        step.frame = self._store(image)
        self.page = {"url": step.url, "title": step.title}
        self._publish_frame(image, step)
        await self._follow_target()

    def refresh(self) -> None:
        """A picture of the page as it is now (a pane just opened), passed on like a live one."""
        page = getattr(self.session, "page", None)
        if page is None:
            return

        async def take() -> None:
            try:
                image = await page.frame(STEP_QUALITY, STEP_WIDTH)
            except Exception as exc:
                logger.debug("Browser pane picture not taken: %s", exc)
                return
            if image:
                self._learn_page(await _url(page))
                self._live_frame(image)
        _keep(asyncio.get_running_loop().create_task(take()))

    def _learn_page(self, url: str) -> None:
        """The page the live pictures show (Chromium's pictures carry no address)."""
        snapshot = getattr(self.session, "snapshot", None)
        if url:
            self.page = {"url": url, "title": snapshot.title if getattr(snapshot, "url", "") == url else ""}

    def _store(self, image: bytes) -> int:
        self._frame_ids += 1
        self.frames[self._frame_ids] = image
        while sum(len(data) for data in self.frames.values()) > MAX_FRAME_BYTES and len(self.frames) > 1:
            oldest, _ = self.frames.popitem(last=False)
            for step in self.steps:
                if step.frame == oldest:
                    step.frame = None
        return self._frame_ids

    def _publish_frame(self, image: bytes, step: Step | None, frame_id: int | None = None) -> None:
        about = {"url": step.url, "title": step.title} if step else self.page    # a live picture: the page last seen
        view = {"id": frame_id if frame_id is not None else (step.frame if step else None), "at": time.time(),
                "step": step.n if step else None, "url": about["url"], "title": about["title"]}
        self.current = view
        if not self.listeners:
            return
        data = {**view, "image": base64.b64encode(image).decode("ascii")}
        for listener in list(self.listeners):
            listener.offer(data)

    # ------------------------------------------------------------------ live pictures (only while a pane watches)
    async def _follow_target(self) -> None:
        """The live pictures follow the page shown (a click may have opened a new tab), or start with a new browser."""
        if self._live_stop is None:
            await self.start_live()
        else:
            from engine.integrations.browser.pane_page import target_of
            if target_of(getattr(self.session, "page", None)) is not self._live_target:
                await self.stop_live()
                await self.start_live()

    async def start_live(self) -> None:
        page = getattr(self.session, "page", None)
        if self._live_stop is not None or page is None or not self.listeners:
            return
        from engine.integrations.browser.pane_page import target_of
        try:
            self._live_stop = await page.live(self._live_frame)
        except Exception as exc:
            logger.debug("Browser pane live pictures not started: %s", exc)
            self._live_stop = None
        self._live_target = target_of(page) if self._live_stop is not None else None

    async def stop_live(self) -> None:
        stop, self._live_stop, self._live_target = self._live_stop, None, None
        if self._live_timer is not None:
            self._live_timer.cancel()
            self._live_timer = None
        if stop is not None:
            await stop()

    def _live_frame(self, image: bytes) -> None:
        if not image:
            return
        self._live_pending = image
        wait = LIVE_FRAME_S - (time.monotonic() - self._live_last)
        if wait <= 0:
            self._flush_live()
        elif self._live_timer is None:
            self._live_timer = asyncio.get_running_loop().call_later(wait, self._flush_live)

    def _flush_live(self) -> None:
        self._live_timer = None
        image, self._live_pending = self._live_pending, None
        if image is None or _FEEDS.get(self.conversation_id) is not self:
            return
        self._live_last = time.monotonic()
        self._frame_ids += 1
        self.frames[self._frame_ids] = image           # only the newest live picture is kept (for /frames/<id>)
        for frame_id in [key for key in self.frames if key != self._frame_ids and not self._is_step_frame(key)]:
            self.frames.pop(frame_id, None)
        self._publish_frame(image, None, self._frame_ids)

    def _is_step_frame(self, frame_id: int) -> bool:
        return any(step.frame == frame_id for step in self.steps)

    # ------------------------------------------------------------------ listeners
    def _publish(self, kind: str, data: dict) -> None:
        for listener in list(self.listeners):
            listener.push(kind, data)

    async def subscribe(self) -> Listener:
        listener = Listener()
        self.listeners.add(listener)
        await self.start_live()
        return listener

    def leave(self, listener: Listener) -> None:
        """
        A pane stream ended: the live pictures stop with the last one (in a task: the stream is being cancelled). A page
        the user still holds goes back to CarlEgid when no pane comes back within HOLD_GRACE_S (a tab put in the
        background closes its stream for a while; a closed window never says goodbye).
        """
        self.listeners.discard(listener)
        if self.listeners:
            return
        if self._live_stop is not None:
            _keep(asyncio.get_running_loop().create_task(self.stop_live()))
        if getattr(self.session, "held", False):
            _keep(asyncio.get_running_loop().create_task(self._release_when_left(self.session)))

    async def _release_when_left(self, session: Any) -> None:
        await asyncio.sleep(HOLD_GRACE_S)
        if self.listeners or self.session is not session or not getattr(session, "held", False):
            return
        session.held = False
        session.snapshot = None                        # the tool reads the page again before deciding anything
        session.record("the browser pane was left: the page went back to CarlEgid", by="user")

    def state_changed(self) -> None:
        """Held / released / opened: every pane draws the new state."""
        self._publish("state", {"held": bool(getattr(self.session, "held", False))})

    def view(self) -> dict:
        return {"steps": [step.view() for step in self.steps], "current": self.current}

    def forget(self) -> None:
        """Every step and picture goes now (the live pictures stop with stop_live())."""
        if self._capture is not None and not self._capture.done():
            self._capture.cancel()
        self.steps.clear()
        self.frames.clear()
        self.current = None
        self.session = None
        self.page = {"url": "", "title": ""}
        self._publish("closed", {})


async def _url(page: Any) -> str:
    try:
        return str(await page.url())
    except Exception:
        return ""


# --------------------------------------------------------------------------- #
# The feeds of the chats
# --------------------------------------------------------------------------- #

_FEEDS: OrderedDict[str, Feed] = OrderedDict()
_TASKS: set[asyncio.Task] = set()


def _keep(task: asyncio.Task) -> None:
    """A background task kept referenced until it ends (the event loop holds only weak references)."""
    _TASKS.add(task)
    task.add_done_callback(_TASKS.discard)


def feed_of(conversation_id: str, create: bool = False) -> Feed | None:
    feed = _FEEDS.get(conversation_id)
    if feed is None and create:
        feed = _FEEDS[conversation_id] = Feed(conversation_id)
        while len(_FEEDS) > MAX_FEEDS:
            _, oldest = next(iter(_FEEDS.items()))
            if oldest.listeners:                       # never one a pane is watching
                _FEEDS.move_to_end(oldest.conversation_id)
                break
            _FEEDS.pop(oldest.conversation_id)
    if feed is not None:
        _FEEDS.move_to_end(conversation_id)
    return feed


def step(session: Any, line: str, by: str = "agent") -> None:
    """A recorded step of a chat's browser session (BrowserSession.record): its line now, its picture shortly after."""
    kind = getattr(session, "kind", "agent")
    feed = feed_of(session.conversation_id, create=True)
    feed.add_step(session, line, by if kind == "agent" else "user_browser")


def closed(session: Any) -> None:
    """
    The chat's browser closed: its feed forgets every step and picture (the user's own browser's session ending changes
    nothing). A feed a pane watches stays, empty, for the browser the chat may open next.
    """
    if getattr(session, "kind", "agent") != "agent":
        return
    feed = _FEEDS.get(session.conversation_id)
    if feed is None or (feed.session is not None and feed.session is not session):
        return
    if not feed.listeners:
        _FEEDS.pop(session.conversation_id, None)
    feed.forget()
    if feed._live_stop is not None:
        _keep(asyncio.get_running_loop().create_task(feed.stop_live()))


def reset() -> None:
    """Tests: no feed left."""
    _FEEDS.clear()
