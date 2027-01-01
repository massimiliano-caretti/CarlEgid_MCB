"""
Target selection, cheapest reliable source first (DESK-07). Imported on use only (a gated desktop action, a desktop
session, the doctor), never at start-up.

Order of the sources, each tried only when the one before cannot tell what is there:

  atspi   the element the program itself exposes (AT-SPI: role, label, states, its box), read through
          atspi_reader.py: in this Python when it has the binding, else ONE long-lived reading program of this
          computer (`python3 -I atspi_reader.py --serve`, ReaderClient) bound to the display and the accessibility
          bus it was started for, ended when idle or closed. GTK 4 reports boxes relative to the window only, so the
          window's own origin comes from X11 (x11.origin); a label inside a button stands for the button
  dom     the authorised DOM of the owner's browser (the browser-carlegid extension, user_browser.py) is the browser
          tools' own path: it is NOT wired here yet, and a browser window falls to the next source (reported as such
          by the doctor, never claimed)
  ocr     local OCR (tesseract, on this computer) of a small crop of the window under the point, kept in memory and
          never written; only a word whose own box holds the point names the target (an icon names nothing); a
          program of privacy.EXCLUDED_APPS is never read
  pixel   only the window under the point (title, program, pid): the element is NOT identified, and the gate treats
          it as sensitive (fail-closed). The vision model on crops (highlight_boxes.py) is the later fourth source:
          no model is called here

The reading program and OCR live in target_reading.py.

Every Located target carries the observation version it was seen in and the target's identity (pid, window,
element path, role, label, point). Before acting, fence() resolves it AGAIN: a different control in the same place,
a relabelled one, a replaced window = stale, re-plan, never act (DeskDive's fencing of stale coordinates). by_label()
finding several matches never picks one: AmbiguousTarget asks the owner to choose (numbered).
"""

from __future__ import annotations

import os
import threading
import time
from dataclasses import dataclass, replace
from typing import Callable

from engine.tools.desktop import gate as desktop_gate
from engine.tools.desktop.confirm import Identity, text_digest
from engine.tools.desktop.target_reading import (
    OCR_MARGIN, OCR_MIN_CONFIDENCE, Ocr, ReaderClient, Word)  # noqa: F401  (Word re-exported)

ATSPI, DOM, OCR, PIXEL, FOCUS = "atspi", "dom", "ocr", "pixel", "focus"
SOURCE_ORDER = (ATSPI, DOM, OCR, PIXEL)
OCR_HALF_WIDTH, OCR_HALF_HEIGHT = 220, 40
ACTING_ROLES = {"push button", "button", "toggle button", "menu item", "link", "check menu item", "radio menu item",
                "check box", "radio button", "combo box", "page tab", "spin button", "slider", "list item",
                "table cell", "tree item", "menu"}
CLICK_ACTIONS = ("click", "press", "activate", "jump", "toggle", "open", "select")
DECORATION = " \t≡•▸▾›»:"     # ≡ • ▸ ▾ › » around a label


class TargetNotFound(LookupError):
    """Nothing on the screen matches what was asked."""


class AmbiguousTarget(LookupError):
    """Several targets match: the owner chooses (never picked among several)."""

    def __init__(self, label: str, candidates: list["Located"]):
        self.label, self.candidates = label, candidates
        super().__init__(self.question())

    def question(self) -> str:
        lines = [f"Several targets match \"{self.label}\": which one?"]
        for number, item in enumerate(self.candidates, 1):
            where = f" at {item.centre()}" if item.centre() else ""
            lines.append(f"  {number}. {item.target.role or 'element'} \"{item.target.name}\" in "
                         f"\"{item.target.window}\"{where}")
        return "\n".join(lines)


@dataclass(frozen=True)
class Located:
    """One target as one observation saw it."""

    target: desktop_gate.Target
    identity: Identity                           # what it IS (observation-free: fence() compares it)
    source: str                                  # atspi | ocr | pixel | focus
    observation: int = 0                         # the observation version it was seen in
    box: tuple[int, int, int, int] | None = None  # on the screen
    element: dict | None = None                  # {"path", "title", "role", "name"}: acting through AT-SPI
    actions: tuple[str, ...] = ()
    editable: bool = False
    text: str = ""                               # what the element holds now (never a password field's)
    window_box: tuple[int, int, int, int] | None = None
    ms: float = 0.0                              # what finding it cost

    @property
    def identified(self) -> bool:
        return bool(self.target.role or self.target.name)

    @property
    def click_action(self) -> str:
        return next((name for name in self.actions if name.lower() in CLICK_ACTIONS), "")

    def centre(self) -> tuple[int, int] | None:
        if self.box and self.box[2] > 0 and self.box[3] > 0:
            return self.box[0] + self.box[2] // 2, self.box[1] + self.box[3] // 2
        return self.identity.point


# --------------------------------------------------------------------------- #
# The resolver
# --------------------------------------------------------------------------- #

def _inside(box, x: int, y: int, margin: int = 0) -> bool:
    return bool(box) and box[2] > 0 and box[3] > 0 and box[0] - margin <= x < box[0] + box[2] + margin \
        and box[1] - margin <= y < box[1] + box[3] + margin


def _area(box) -> int:
    return box[2] * box[3]


def normalise(label: str) -> str:
    return " ".join((label or "").strip(DECORATION).split()).casefold()


def _multiline(states) -> bool | None:
    states = set(states or ())
    if "multi-line" in states:
        return True
    if "single-line" in states:
        return False
    return None


def _actionable(node: dict) -> bool:
    actions = [name.lower() for name in node.get("actions") or ()]
    return bool(node.get("editable")) or node.get("role") in ACTING_ROLES or any(
        name in CLICK_ACTIONS for name in actions)


class Resolver:
    """at_point / at_focus / by_label -> Located; fence(located) -> "" when it is still the same target."""

    def __init__(self, reader: ReaderClient | None = None, *, ocr: Ocr | None = None, window_at=None, focused=None,
                 origin=None, sources: tuple[str, ...] = SOURCE_ORDER, clock: Callable[[], float] = time.perf_counter):
        self.reader = reader if reader is not None else ReaderClient()
        self.ocr = ocr if ocr is not None else Ocr()
        self._window_at, self._focused, self._origin = window_at, focused, origin
        self.sources = sources
        self.clock = clock
        self.version = 0
        self._windows: list[dict] | None = None
        self._dumps: dict[tuple, list[dict]] = {}
        self.used: dict[str, int] = {}             # how often each source named the target

    # ---- observations
    def observe(self) -> int:
        """A new observation: what was read before is not trusted any more."""
        self.version += 1
        self._windows = None
        self._dumps.clear()
        return self.version

    def _x11(self, name: str, *args):
        override = {"window_at": self._window_at, "focused_window": self._focused, "origin": self._origin}[name]
        if override is not None:
            return override(*args)
        if not os.environ.get("DISPLAY"):
            return None
        try:
            from engine.tools.desktop import x11

            return getattr(x11, name)(*args)
        except Exception:                              # no X server, a window that vanished: not identified
            return None

    def _atspi_windows(self) -> list[dict]:
        if self._windows is None:
            answer = self.reader.call({"op": "windows"}) if ATSPI in self.sources else {"error": "off"}
            self._windows = [] if answer.get("error") else list(answer.get("windows") or [])
        return self._windows

    def _at(self, window: dict, x: int, y: int) -> list[dict] | None:
        """The elements holding a window point (None: the reader cannot answer that, a full dump is read instead)."""
        key = ("at", tuple(window.get("path") or ()), window.get("title", ""), x, y)
        if key not in self._dumps:
            answer = self.reader.call({"op": "at", "path": window["path"], "title": window["title"], "x": x, "y": y})
            if answer.get("error") == "request":
                return None
            self._dumps[key] = [] if answer.get("error") else list(answer.get("nodes") or [])
        return self._dumps[key]

    def _focus(self, window: dict) -> list[dict]:
        key = ("focus", tuple(window.get("path") or ()), window.get("title", ""))
        if key not in self._dumps:
            answer = self.reader.call({"op": "focus", "path": window["path"], "title": window["title"]})
            if answer.get("error") == "request":           # an older reader: the whole window
                self._dumps[key] = [node for node in self._dump(window) if "focused" in (node.get("states") or ())]
            else:
                self._dumps[key] = [] if answer.get("error") else list(answer.get("nodes") or [])
        return self._dumps[key]

    def _dump(self, window: dict) -> list[dict]:
        key = (tuple(window.get("path") or ()), window.get("title", ""))
        if key not in self._dumps:
            answer = self.reader.call({"op": "dump", "path": window["path"], "title": window["title"], "bounds": True,
                                       "max_text": 20000})
            self._dumps[key] = [] if answer.get("error") else list(answer.get("nodes") or [])
        return self._dumps[key]

    def _matching_window(self, info, active: bool = False) -> dict | None:
        windows = self._atspi_windows()
        if info is not None:
            same = [window for window in windows if window.get("title") == info.title
                    and (not window.get("pid") or not info.pid or window.get("pid") == info.pid)]
            if len(same) == 1:
                return same[0]
            if len(same) > 1:
                return None                            # two identical windows: never guessed
        if active:
            front = [window for window in windows if window.get("active")]
            return front[0] if len(front) == 1 else None
        return None

    def _window_origin(self, info) -> tuple[int, int] | None:
        if info is None:
            return None
        return self._x11("origin", info.window) or (info.x, info.y)

    # ---- one element as a Located
    def _from_node(self, node: dict, window: dict, info, origin, point, started: float) -> Located:
        role, name = str(node.get("role") or ""), str(node.get("name") or "")
        bounds = node.get("bounds")
        box = (origin[0] + bounds[0], origin[1] + bounds[1], bounds[2], bounds[3]) if bounds and origin else None
        app = (getattr(info, "app", "") or window.get("app") or "")
        pid = getattr(info, "pid", None) or window.get("pid") or None
        text = "" if role == "password text" else str(node.get("text") or "")
        target = desktop_gate.Target(role=role, name=name, app=app, window=window.get("title", ""), pid=pid,
                                     secret=role == "password text", multiline=_multiline(node.get("states")),
                                     source=ATSPI)
        identity = Identity(pid=pid, window=target.window, app=app, element="/".join(map(str, node.get("path") or ())),
                            role=role, label=name, point=point, text_digest=text_digest(text))
        window_box = (origin[0], origin[1], info.width, info.height) if origin and info is not None else None
        self.used[ATSPI] = self.used.get(ATSPI, 0) + 1
        return Located(target, identity, ATSPI, self.version, box,
                       {"path": list(node.get("path") or []), "title": window.get("title", ""), "role": role,
                        "name": name}, tuple(node.get("actions") or ()), bool(node.get("editable")), text, window_box,
                       round((self.clock() - started) * 1000, 3))

    def _pixel(self, info, point, started: float, source: str = PIXEL) -> Located:
        target = desktop_gate.Target(app=getattr(info, "app", ""), window=getattr(info, "title", ""),
                                     pid=getattr(info, "pid", None), source=source)
        identity = Identity(pid=target.pid, window=target.window, app=target.app, point=point)
        window_box = (info.x, info.y, info.width, info.height) if info is not None else None
        self.used[source] = self.used.get(source, 0) + 1
        return Located(target, identity, source, self.version, None, None, window_box=window_box,
                       ms=round((self.clock() - started) * 1000, 3))

    # ---- by point
    def _atspi_point(self, info, x: int, y: int, started: float) -> Located | None:
        window = self._matching_window(info)
        origin = self._window_origin(info)
        if window is None or origin is None:
            return None
        rx, ry = x - origin[0], y - origin[1]
        nodes = self._at(window, rx, ry)
        if nodes is None:
            nodes = self._dump(window)
        inside = [node for node in nodes if _inside(node.get("bounds"), rx, ry)]
        if not inside:
            return None
        node = min(inside, key=lambda item: _area(item["bounds"]))
        if not _actionable(node):                      # a label inside a button stands for the button
            path = list(node.get("path") or [])
            owners = [item for item in inside if _actionable(item)
                      and path[:len(item.get("path") or [])] == list(item.get("path") or [])]
            if owners:
                node = max(owners, key=lambda item: len(item.get("path") or []))
        return self._from_node(node, window, info, origin, (x, y), started)

    def _ocr_point(self, info, x: int, y: int, started: float) -> Located | None:
        from engine.tools.desktop.privacy import excluded

        if info is None or excluded(info.app, info.title):
            return None                                # a private program is never read
        left, top = max(info.x, x - OCR_HALF_WIDTH), max(info.y, y - OCR_HALF_HEIGHT)
        right = min(info.x + info.width, x + OCR_HALF_WIDTH)
        bottom = min(info.y + info.height, y + OCR_HALF_HEIGHT)
        words = [word for word in self.ocr.words((left, top, right - left, bottom - top))
                 if word.confidence >= OCR_MIN_CONFIDENCE]
        hit = next((word for word in words if _inside(word.box, x, y, OCR_MARGIN)), None)
        if hit is None:
            return None                                # the point is on no word: nothing names it
        line = [word for word in words if word.line == hit.line]
        label = " ".join(word.text for word in line)
        boxes = [word.box for word in line]
        box = (min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[0] + b[2] for b in boxes)
               - min(b[0] for b in boxes), max(b[1] + b[3] for b in boxes) - min(b[1] for b in boxes))
        target = desktop_gate.Target(name=label, app=info.app, window=info.title, pid=info.pid, source=OCR)
        identity = Identity(pid=info.pid, window=info.title, app=info.app, element=f"ocr:{label}", label=label,
                            point=(x, y))
        self.used[OCR] = self.used.get(OCR, 0) + 1
        return Located(target, identity, OCR, self.version, box, window_box=(info.x, info.y, info.width, info.height),
                       ms=round((self.clock() - started) * 1000, 3))

    def at_point(self, x: int, y: int) -> Located:
        started = self.clock()
        info = self._x11("window_at", x, y)
        for source in self.sources:
            found = None
            if source == ATSPI and info is not None:
                found = self._atspi_point(info, x, y, started)
            elif source == OCR:
                found = self._ocr_point(info, x, y, started)
            if found is not None:
                return found
        return self._pixel(info, (x, y), started)

    # ---- the focus
    def at_focus(self) -> Located:
        started = self.clock()
        info = self._x11("focused_window")
        # without an X11 window holding the focus, only a Wayland session's own accessibility bus is asked
        if ATSPI in self.sources and (info is not None or self._focused is not None
                                      or os.environ.get("WAYLAND_DISPLAY")):
            window = self._matching_window(info, active=True)
            if window is not None:
                focused = self._focus(window)
                if focused:
                    origin = self._window_origin(info) if info is not None else None
                    found = self._from_node(focused[-1], window, info, origin, None, started)
                    return replace(found, target=replace(found.target, source=FOCUS))
        return self._pixel(info, None, started, FOCUS)

    # ---- what the screen shows (DESK-14's observe)
    def windows(self) -> list[dict]:
        """The windows the accessibility bus lists now (title, app, active), from this observation."""
        return list(self._atspi_windows())

    def elements(self, window: dict) -> list[dict]:
        """The elements one of those windows exposes (role, name, states, bounds; never a password field's text)."""
        return list(self._dump(window))

    # ---- by label
    def by_label(self, label: str, role: str = "", window_title: str = "") -> Located:
        """The one element so named (role and window narrow it); several -> AmbiguousTarget, none -> TargetNotFound."""
        started = self.clock()
        wanted = normalise(label)
        matches: list[tuple[dict, dict]] = []
        for window in self._atspi_windows():
            if window_title and window.get("title") != window_title:
                continue
            for node in self._dump(window):
                if normalise(node.get("name", "")) == wanted and (not role or node.get("role") == role):
                    matches.append((node, window))
        # a label inside a matching button is the same target
        kept = [(node, window) for node, window in matches if not any(
            other is not node and other_window is window and _actionable(other)
            and list(node.get("path") or [])[:len(other.get("path") or [])] == list(other.get("path") or [])
            for other, other_window in matches)]
        located = []
        for node, window in kept:
            info = self._x11_for(window)
            origin = self._window_origin(info)
            located.append(self._from_node(node, window, info, origin, None, started))
        if len(located) > 1:
            raise AmbiguousTarget(label, located)
        if not located:
            raise TargetNotFound(f"nothing named \"{label}\" is exposed on the screen")
        return located[0]

    def _x11_for(self, window: dict):
        """The X11 window of an AT-SPI window (by its title, the one under the screen's windows), None elsewhere."""
        try:
            from engine.tools.desktop import x11

            if not os.environ.get("DISPLAY") or self._window_at is not None:
                return None
            with x11._Connection() as connection:
                for candidate in reversed(x11._children(connection, connection.root)):
                    box = x11._attributes(connection, candidate)
                    if box is None or box.map_state != 2:
                        continue
                    info = x11._describe(connection, candidate, box)
                    if info is not None and info.title == window.get("title"):
                        return info
        except Exception:
            return None
        return None

    # ---- fencing stale targets
    def again(self, located: Located) -> Located | None:
        """The same request resolved on a NEW observation (None when it cannot be asked again)."""
        self.observe()
        if located.identity.point is not None and located.source != FOCUS:
            return self.at_point(*located.identity.point)
        if located.source == FOCUS or located.target.source == FOCUS:
            return self.at_focus()
        if located.element:
            try:
                return self.by_label(located.target.name, located.target.role, located.target.window)
            except LookupError:
                return None
        return None

    def fence(self, located: Located, text_matters: bool = False) -> str:
        """"" when the target is still the same; else why it is stale (re-plan, never act)."""
        now = self.again(located)
        if now is None:
            return "the target is gone"
        before = located.identity if text_matters else replace(located.identity, text_digest="")
        after = now.identity if text_matters else replace(now.identity, text_digest="")
        if located.source == PIXEL and now.source != PIXEL:
            after = replace(after, element="", role="", label="")     # it was not identified then: same place
        return "; ".join(before.changes(after))


# --------------------------------------------------------------------------- #
# One resolver for today's gated tools
# --------------------------------------------------------------------------- #

_SHARED: Resolver | None = None
_SHARED_LOCK = threading.Lock()


def shared() -> Resolver:
    """The resolver of the gated tools (desktop_agent.gate_existing_tools): each call is a new observation."""
    global _SHARED
    with _SHARED_LOCK:
        if _SHARED is None:
            _SHARED = Resolver()
        return _SHARED


def close_shared() -> None:
    """Ends the shared reading program (a session or the bench's display ended)."""
    with _SHARED_LOCK:
        if _SHARED is not None:
            _SHARED.reader.close()

