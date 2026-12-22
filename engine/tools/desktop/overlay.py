"""
The desktop agent's overlay (DESK-05): what CarlEgid is doing on the screen, drawn over it, never in its way. Behind
desktop_agent.overlay (off by default, inside desktop_agent.enabled): off, nothing here is imported; session.py,
stop.py, x11.py and the capture paths look this module up in sys.modules only.

  Board            one per desktop (this process drives one): the ink items (virtual pointer, arrows, boxes, circles,
                   highlights, notes, each with its id: cleared one by one or all) and the state always in view
                   (mode, listening, capturing, target, next action, the execution speed); a version the interface
                   waits on (long poll) and the X11 window (overlay_window.py) is told about
  attach()         a desktop session opened (session.open_session): its steps feed the board
  before_input()   right before an acting step's input (background, direct): the target and the next action shown,
                   the virtual pointer on the target, then the pause of the execution speed (deliberate 0.9 s, balanced
                   0.3 s, fast none; kept apart from the model choice). It runs inside the session's stoppable stage
                   and the target is identified again AFTER it (session._stale)
  after_step()     guide: the ink shows where to click and what to type (pointer, circle, the element's box, the field
                   highlighted, a note with the words; an arrow from the previous guided point); simulation: the target
                   and the planned action; other outcomes: the bar says what happened
  stopped()        called by stop.py's trip() before anything else, from any thread: every item cleared, the next
                   action blanked, the X11 window unmapped at once (the Stop button, Escape twice, the voice, the
                   watchdog, the chip switched off)
  fenced()         every frame CarlEgid grabs for a model (take_screenshot, the continuous capture, the visual check)
                   is taken with the ink and the bar withdrawn: the X11 window unmapped and the server synchronised, and
                   the interface's ink hidden and acknowledged, BEFORE the grab; shown again after it. Nothing shown:
                   no wait at all
"""

from __future__ import annotations

import asyncio
import itertools
import string
import sys
import threading
import time
import weakref
from typing import Any, Awaitable, Callable

from engine.core.i18n import mark, msg, translated_now

SPEEDS = {"deliberate": 0.9, "balanced": 0.3, "fast": 0.0}     # seconds the next action is shown before its input
DEFAULT_SPEED = "balanced"
KINDS = ("pointer", "arrow", "box", "circle", "highlight", "note")
MAX_ITEMS = 24
WINDOW_FENCE_S = 0.25                    # the X11 window's acknowledgement of a hide, at most
BROWSER_FENCE_S = 0.2                    # the interface's, at most (only while it says its ink is shown)
BROWSER_SHOWN_S = 30.0                   # an interface that has not said anything for this long shows nothing
DEFAULT_KEYS = "clear=ctrl+alt+k bar=ctrl+alt+b"

# The words of the ink and of the bar ({key, params}: the interface translates them, the X11 bar gets them translated)
CLICK = mark("Click “{name}”")
CLICK_HERE = mark("Click here")
DOUBLE = mark("Double-click here")
RIGHT = mark("Right-click here")
TYPE = mark("Type “{text}”")
PRESS = mark("Press {keys}")
OPEN = mark("Open {what}")
SCROLL = mark("Scroll here")
PLANNED = mark("Planned: {what}")
NEXT = mark("Next: {what}")
TARGET = mark("Target: {what}")
DONE = mark("Done: {what}")
NOT_SENT = mark("Not sent: {what}")
STOPPED = mark("Stopped: the ink was cleared")
LISTENING = mark("Listening")
CAPTURING = mark("Capturing")
MODES = {"guide": mark("Guide"), "simulation": mark("Simulation"), "background": mark("In background"),
         "direct": mark("Direct")}
SPEED_WORDS = {"deliberate": mark("Deliberate"), "balanced": mark("Balanced"), "fast": mark("Fast")}
BAR_LABELS = {"clear": mark("Clear the ink"), "stop": mark("Stop"), "tray_stop": mark("Stop the desktop agent"),
              "tray_clear": mark("Clear the ink"), "tray_bar": mark("Show or hide the bar")}


def words(template: str, **params: Any) -> dict:
    return {"key": template, "params": {name: str(value)[:80] for name, value in params.items()}}


class Board:
    def __init__(self):
        self.lock = threading.Lock()
        self.version = 0
        self.items: list[dict] = []
        self.status: dict[str, Any] = {"mode": "", "listening": False, "capturing": False, "target": None,
                                       "next": None, "last": None, "speed": DEFAULT_SPEED, "chat": "", "bar": True}
        self.screen: tuple[int, int] | None = None
        self.settings = None
        self.window = None                   # overlay_window.Window, when the X11 window runs
        self.x11_why = ""                    # why it does not ("" = it does, or it was not tried yet)
        self.fence = 0                       # > 0 while a frame is grabbed: the interface hides its ink
        self.browser = {"visible": False, "fence": 0, "seen": 0.0}
        self.language = "en"
        self.last_point: tuple[int, int] | None = None
        self.last_stop_ms: float | None = None
        self._ids = itertools.count(1)
        self._wakers: list[Callable[[], None]] = []
        self._fence_seen = threading.Condition(self.lock)

    # ---- the state
    def snapshot(self) -> dict:
        with self.lock:
            return {"version": self.version, "items": [dict(item) for item in self.items], "status": dict(self.status),
                    "screen": list(self.screen) if self.screen else None, "fence": self.fence,
                    "speeds": list(SPEEDS), "x11": self.window is not None and self.window.ready,
                    "x11_why": self.x11_why, "keys": self.keys()}

    def keys(self) -> dict[str, str]:
        from engine.tools.desktop.overlay_window import keys_of

        section = getattr(self.settings, "desktop_agent", None)
        return keys_of(getattr(section, "overlay_keys", DEFAULT_KEYS) if section is not None else DEFAULT_KEYS)

    def changed(self, push: bool = True) -> None:
        with self.lock:
            self.version += 1
            wakers, self._wakers = self._wakers, []
        for wake in wakers:
            wake()
        if push and self.window is not None:
            self.window.draw(self.items_for_window(), self.bar())

    async def wait(self, since: int, timeout: float) -> dict:
        """The state as soon as its version is past `since` (at most `timeout` seconds): the interface's long poll."""
        if self.version <= since:
            loop = asyncio.get_running_loop()
            event = asyncio.Event()
            with self.lock:
                waiting = self.version <= since
                if waiting:
                    self._wakers.append(lambda: loop.call_soon_threadsafe(event.set))
            if waiting:
                try:
                    await asyncio.wait_for(event.wait(), timeout)
                except asyncio.TimeoutError:
                    pass
        return self.snapshot()

    def put(self, items: list[dict], replace_auto: bool = False) -> list[str]:
        with self.lock:
            if replace_auto:
                self.items = [item for item in self.items if not item.get("auto")]
            ids = []
            for item in items:
                if item.get("kind") not in KINDS:
                    continue
                item = {**item, "id": item.get("id") or f"i{next(self._ids)}"}
                self.items = [old for old in self.items if old["id"] != item["id"]] + [item]
                ids.append(item["id"])
            del self.items[:-MAX_ITEMS]
        self.changed()
        return ids

    def clear(self, item_id: str | None = None) -> int:
        with self.lock:
            before = len(self.items)
            self.items = [item for item in self.items if item_id is not None and item["id"] != item_id]
            gone = before - len(self.items)
            if item_id is None:
                self.last_point = None
        self.changed()
        return gone

    def set_status(self, **fields) -> None:
        with self.lock:
            if all(self.status.get(name) == value for name, value in fields.items()):
                return
            self.status.update(fields)
        self.changed()

    # ---- what the X11 window shows
    def _localized(self, text: dict | None) -> str:
        """{key, params[, prefix]} in the language of the interface (the prefix's {what} is the inner text)."""
        if not text:
            return ""
        inner = _format(text["key"], text.get("params") or {}, self.language)
        return _format(text["prefix"], {"what": inner}, self.language) if text.get("prefix") else inner

    def items_for_window(self) -> list[dict]:
        with self.lock:
            items = [dict(item) for item in self.items]
        for item in items:
            for field in ("label", "text"):
                if isinstance(item.get(field), dict):
                    item[field] = self._localized(item[field])
        return items

    def bar(self) -> dict:
        status = dict(self.status)
        first = [self._localized(words(MODES.get(status["mode"], status["mode"] or "Guide")))]
        first += [self._localized(words(LISTENING))] if status["listening"] else []
        first += [self._localized(words(CAPTURING))] if status["capturing"] else []
        first += [self._localized(words(SPEED_WORDS.get(status["speed"], status["speed"])))]
        lines = [" · ".join(part for part in first if part)]
        for field in ("target", "next", "last"):
            if status.get(field):
                lines.append(self._localized(status[field]))
        return {"lines": lines, "show": bool(status.get("bar", True)),
                "labels": {name: self._localized(words(text)) for name, text in BAR_LABELS.items()}}


_TRANSLATED: dict[tuple[str, str], str] = {}


def _format(key: str, params: dict, language: str) -> str:
    names = [name for _, name, _, _ in string.Formatter().parse(key) if name]
    try:
        return _translated(key, language, names).format(**params)
    except (KeyError, IndexError, ValueError):
        return key


def _translated(key: str, language: str, names: list[str]) -> str:
    """The catalog's template of `key` in `language` (its placeholders kept), read once per language and key."""
    found = _TRANSLATED.get((language, key))
    if found is None:
        found = translated_now([msg(key, **{name: "{" + name + "}" for name in names})], language)[0] \
            if language and language != "en" else key
        _TRANSLATED[(language, key)] = found
    return found


BOARD = Board()
# the sessions opened with the overlay on: loaded once, the module stays in sys.modules, so a session opened after
# the switch went off (or a test's) is never paced nor drawn
ATTACHED: "weakref.WeakSet" = weakref.WeakSet()


# --------------------------------------------------------------------------- #
# The session's steps
# --------------------------------------------------------------------------- #

def attach(session, settings) -> None:
    """A desktop session opened with desktop_agent.overlay on: its mode in view, its steps drawn, its stop clears."""
    if BOARD.settings is None:                         # the owner's later choice (the bar) stays in memory
        BOARD.settings = settings
        set_speed(str(getattr(getattr(settings, "desktop_agent", None), "overlay_speed", "") or DEFAULT_SPEED))
    BOARD.set_status(mode=session.scope.mode, chat=session.owner.chat_id)
    previous = session.after_step

    def after(done_session, record) -> None:
        if previous is not None:
            previous(done_session, record)
        try:
            after_step(done_session, record)
        except Exception:                              # the overlay never changes a step's outcome
            pass
    session.after_step = after
    session.release_hooks.append(lambda: ended(session))
    ATTACHED.add(session)
    from engine.tools.desktop import overlay_window

    overlay_window.ensure(settings, BOARD)


def _screen() -> tuple[int, int] | None:
    if BOARD.screen is None:
        try:
            from engine.tools.desktop import x11_image

            BOARD.screen = x11_image.screen_size()
        except Exception:                              # no X display: the interface maps the ink on the video
            return None
    return BOARD.screen


def _where(session, planned) -> tuple[tuple[int, int] | None, tuple[int, int, int, int] | None]:
    """(the point the step lands on, the box of its element) where they are known."""
    identity, arguments = planned.identity, planned.arguments or {}
    point = getattr(identity, "point", None)
    if point is None and isinstance(arguments.get("x"), int) and isinstance(arguments.get("y"), int):
        point = (arguments["x"], arguments["y"])
    bounds = None
    ref = str(arguments.get("ref") or "").strip()
    if ref:
        try:
            from engine.tools.desktop import accessibility

            snapshot = accessibility.recall(session.owner.chat_id)
            node = snapshot.node(ref) if snapshot is not None else None
            if node is not None:
                bounds = node.bounds if node.bounds and node.bounds[2] > 0 and node.bounds[3] > 0 else None
                point = point or node.centre()
        except Exception:
            pass
    return (tuple(point) if point else None), bounds


def label_of(planned) -> dict:
    """The step in the owner's words, translatable; a secret is never shown (gated.describe masks it)."""
    summary = str(planned.summary or "")
    kind, target = planned.action.kind, planned.action.target
    name = (target.name if target is not None else "") or ""
    head = summary.split(" ", 1)[0].lower()
    if head == "type" or kind == "type":
        text = summary.split(":", 1)[1].strip().strip('"') if ":" in summary else ""
        return words(TYPE, text=text[:60])
    if head == "press" or kind == "key":
        return words(PRESS, keys=planned.action.keys or summary[6:])
    if summary.startswith("double") or kind == "double_click":
        return words(DOUBLE)
    if summary.startswith("right") or kind == "right_click":
        return words(RIGHT)
    if kind == "scroll":
        return words(SCROLL)
    if kind.startswith("open") or head == "open":
        return words(OPEN, what=(name or summary.split(" ", 1)[-1])[:60])
    return words(CLICK, name=name) if name else words(CLICK_HERE)


def _target_words(planned) -> dict:
    target = planned.action.target
    what = (f"{target.name} ({target.app})" if target.app else target.name) if target is not None and target.name \
        else (target.app if target is not None and target.app else "")
    return words(TARGET, what=what or "—")


def _ink_for(session, planned, label: dict, guided: bool) -> list[dict]:
    point, bounds = _where(session, planned)
    typing = label["key"] == TYPE
    items: list[dict] = []
    if guided and point and BOARD.last_point and BOARD.last_point != point:
        items.append({"kind": "arrow", "x": BOARD.last_point[0], "y": BOARD.last_point[1], "x2": point[0],
                      "y2": point[1], "auto": True})
    if bounds:
        items.append({"kind": "highlight" if typing else "box", "x": bounds[0] - 4, "y": bounds[1] - 4,
                      "w": bounds[2] + 8, "h": bounds[3] + 8, "auto": True})
    if point:
        if guided and not bounds:
            items.append({"kind": "circle", "x": point[0], "y": point[1], "r": 26, "auto": True})
        items.append({"id": "pointer", "kind": "pointer", "x": point[0], "y": point[1], "label": label, "auto": True})
        if guided:
            BOARD.last_point = point
    else:                                              # keys, an opening: a note at the top of the screen
        size = _screen() or (1280, 720)
        items.append({"kind": "note", "x": max(0, size[0] // 2 - 160), "y": 64, "text": label, "auto": True})
    return items


async def before_input(session, planned) -> None:
    """Right before an acting step's input: its target and next action shown, then the execution speed's pause."""
    if session not in ATTACHED:
        return
    label = label_of(planned)
    BOARD.set_status(target=_target_words(planned), next={**label, "prefix": NEXT}, last=None)
    BOARD.put(_ink_for(session, planned, label, guided=False), replace_auto=True)
    pause = SPEEDS.get(BOARD.status.get("speed"), SPEEDS[DEFAULT_SPEED])
    if pause > 0:
        await asyncio.sleep(pause)


def after_step(session, record) -> None:
    planned = getattr(record, "planned", None)
    if planned is None:
        return
    label = label_of(planned)
    if record.status == "guided":
        BOARD.put(_ink_for(session, planned, label, guided=True), replace_auto=True)
        BOARD.set_status(target=_target_words(planned), next={**label, "prefix": NEXT}, last=None)
    elif record.status == "simulated":
        BOARD.put(_ink_for(session, planned, label, guided=False), replace_auto=True)
        BOARD.set_status(target=_target_words(planned), next={**label, "prefix": PLANNED}, last=None)
    elif record.status == "done":
        BOARD.set_status(next=None, last={**label, "prefix": DONE})
    else:
        BOARD.set_status(next=None, last={**label, "prefix": NOT_SENT})


def ended(session) -> None:
    """The session is over (its time, the chip off, a cancel): its own ink goes; the bar stays with what happened."""
    if BOARD.status.get("chat") != session.owner.chat_id:
        return                                         # another chat's session already shows its own
    with BOARD.lock:
        BOARD.items = [item for item in BOARD.items if not item.get("auto")]
        BOARD.last_point = None
        BOARD.status.update(next=None, target=None)
    BOARD.changed()


def stopped(desktop: str = "") -> float:
    """The priority stop (stop.py, any thread, before anything else): every item gone, the window unmapped now.
    Returns the milliseconds it took to send it."""
    started = time.perf_counter()
    with BOARD.lock:
        BOARD.items = []
        BOARD.last_point = None
        BOARD.status.update(next=None, target=None, last={"key": STOPPED, "params": {}})
    BOARD.changed()
    BOARD.last_stop_ms = round((time.perf_counter() - started) * 1000, 3)
    return BOARD.last_stop_ms


def set_speed(speed: str) -> bool:
    if speed not in SPEEDS:
        return False
    BOARD.set_status(speed=speed)
    return True


def set_listening(on: bool) -> None:
    BOARD.set_status(listening=bool(on))


def set_capturing(on: bool) -> None:
    BOARD.set_status(capturing=bool(on))


def window_event(name: str) -> None:
    """The X11 bar's buttons, its tray menu, its shortcuts (the owner's own gestures on this computer)."""
    if name == "clear":
        BOARD.clear()
    elif name == "bar":
        BOARD.set_status(bar=not BOARD.status.get("bar", True))
    elif name == "stop":
        from engine.tools.desktop import stop as desktop_stop

        desktop_stop.switch_for(desktop_stop.current_desktop()).trip("button")


def shutdown() -> None:
    """desktop_agent switched off, the engine stopping: the ink gone, the X11 window closed."""
    with BOARD.lock:
        BOARD.items = []
    window, BOARD.window = BOARD.window, None
    if window is not None:
        window.close()
    BOARD.changed(push=False)


# --------------------------------------------------------------------------- #
# The frames' fence
# --------------------------------------------------------------------------- #

def _browser_shows() -> bool:
    seen = BOARD.browser
    return bool(seen["visible"]) and time.monotonic() - seen["seen"] < BROWSER_SHOWN_S


def browser_view(visible: bool, fence: int = 0) -> dict:
    """The interface says whether its ink is shown, and which fence it has honoured (its ink hidden)."""
    with BOARD.lock:
        BOARD.browser.update(visible=bool(visible), seen=time.monotonic(),
                             fence=max(int(fence or 0), BOARD.browser["fence"]))
        BOARD._fence_seen.notify_all()
    return {"fence": BOARD.fence}


def _withdraw() -> int:
    """Blocking: the ink withdrawn everywhere it shows; returns the fence number (0 = nothing to withdraw)."""
    window = BOARD.window
    shown_x = window is not None and window.ready and window.shows()
    shown_browser = _browser_shows()
    if not shown_x and not shown_browser:
        return 0
    with BOARD.lock:
        BOARD.fence += 1
        fence = BOARD.fence
    if shown_browser:
        BOARD.changed(push=False)
    if shown_x:
        window.hide(WINDOW_FENCE_S)
    try:
        asyncio.get_running_loop()                     # on the event loop: the interface's answer cannot arrive
        shown_browser = False
    except RuntimeError:
        pass
    if shown_browser:
        deadline = time.monotonic() + BROWSER_FENCE_S
        with BOARD.lock:
            while BOARD.browser["fence"] < fence and time.monotonic() < deadline:
                BOARD._fence_seen.wait(max(0.0, deadline - time.monotonic()))
    return fence


def _restore(fence: int) -> None:
    if not fence:
        return
    window = BOARD.window
    if window is not None and window.ready:
        window.show()
    with BOARD.lock:
        if BOARD.fence == fence:
            BOARD.fence = 0
    BOARD.changed(push=False)


async def fenced(awaitable: Awaitable):
    """A frame grabbed with the ink withdrawn (take_screenshot, the continuous capture)."""
    fence = await asyncio.to_thread(_withdraw) if (BOARD.window is not None or _browser_shows()) else 0
    try:
        return await awaitable
    finally:
        _restore(fence)


def fenced_sync(grab: Callable[[], Any]) -> Any:
    """The same for a blocking grab (x11_image.grab, run in a worker thread)."""
    fence = _withdraw() if (BOARD.window is not None or _browser_shows()) else 0
    try:
        return grab()
    finally:
        _restore(fence)


def ink_windows() -> frozenset[int]:
    """The X11 windows of the overlay: never a target, never a window covering another (x11.py skips them)."""
    window = BOARD.window
    return window.xids if window is not None else frozenset()


def installed() -> bool:
    return "engine.tools.desktop.overlay" in sys.modules
