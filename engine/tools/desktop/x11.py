"""
The few X11 calls of the desktop agent's safety paths, through the system's own libX11 / libXtst / libXi with ctypes
(no Python package, nothing installed): imported only when one of them is needed (a stop, a gated click), never at
start-up. Every call opens its own short connection to $DISPLAY (the X server of the session, or XWayland's) and
closes it; an X error (a window that vanished) never ends the process: a private error handler is in place during
the call and the previous one is restored afterwards.

  release_held()        every key the X server holds down and every pressed mouse button released with XTest (the
                        stop path, DESK-03), then synchronised: (keycodes, buttons) released
  held()                (keycodes, buttons) down now; the keycodes never leave this module as text: no key is logged
  window_at(x, y)       the top-level window under a screen point: its title, program class and pid (DESK-GATE's
                        identity of a pixel target; None where it cannot be told)
  origin(window)        where the window's own (0, 0) is on the screen (DESK-07 places accessibility boxes with it)
  pointer(), xinput2()  where the pointer is (DESK-04: Background never moves it); is XInput2 there (Direct)
  fence()               the server's time once it has handled every request already sent (DESK-03's acknowledgement)
  bind_keysyms()        characters the keyboard lacks bound to free keycodes for a whole typing (keymap.py)
  EscapeWatcher         XInput2 raw key events of the root window, ONLY the Escape key compared, every other key
                        dropped unread: two Escape presses within a second call the stop (DESK-03). Never a
                        keylogger: nothing is kept, counted or written but the time of the last Escape
  available()           "" when X11 can be reached here, else why not
"""

from __future__ import annotations

import ctypes
import ctypes.util
import os
import select
import sys
import threading
import time
from dataclasses import dataclass
from typing import Callable

_LOCK = threading.Lock()
_LIBS: dict[str, object] = {}
XK_ESCAPE = 0xFF1B
XI_RAW_KEY_PRESS = 13
GENERIC_EVENT = 35
BUTTON_MASKS = {1: 1 << 8, 2: 1 << 9, 3: 1 << 10, 4: 1 << 11, 5: 1 << 12}


class X11Unavailable(RuntimeError):
    """No X server reachable here (no DISPLAY, no libX11, a refused connection)."""


def _lib(name: str, soname: str):
    if name not in _LIBS:
        path = ctypes.util.find_library(name) or soname
        try:
            _LIBS[name] = ctypes.CDLL(path)
        except OSError as exc:
            raise X11Unavailable(f"{soname} is not available: {exc}") from exc
    return _LIBS[name]


def _x11():
    lib = _lib("X11", "libX11.so.6")
    if not getattr(lib, "_carlegid_typed", False):
        voidp, ulong, uint, cint = ctypes.c_void_p, ctypes.c_ulong, ctypes.c_uint, ctypes.c_int
        lib.XOpenDisplay.restype, lib.XOpenDisplay.argtypes = voidp, [ctypes.c_char_p]
        lib.XCloseDisplay.argtypes = [voidp]
        lib.XSync.argtypes = [voidp, cint]
        lib.XFlush.argtypes = [voidp]
        lib.XQueryKeymap.argtypes = [voidp, ctypes.c_char_p]
        lib.XDefaultRootWindow.restype, lib.XDefaultRootWindow.argtypes = ulong, [voidp]
        lib.XQueryPointer.argtypes = [voidp, ulong, ctypes.POINTER(ulong), ctypes.POINTER(ulong),
                                      ctypes.POINTER(cint), ctypes.POINTER(cint), ctypes.POINTER(cint),
                                      ctypes.POINTER(cint), ctypes.POINTER(uint)]
        lib.XQueryTree.argtypes = [voidp, ulong, ctypes.POINTER(ulong), ctypes.POINTER(ulong),
                                   ctypes.POINTER(ctypes.POINTER(ulong)), ctypes.POINTER(uint)]
        lib.XFree.argtypes = [voidp]
        lib.XInternAtom.restype, lib.XInternAtom.argtypes = ulong, [voidp, ctypes.c_char_p, cint]
        lib.XGetWindowProperty.argtypes = [voidp, ulong, ulong, ctypes.c_long, ctypes.c_long, cint, ulong,
                                           ctypes.POINTER(ulong), ctypes.POINTER(cint), ctypes.POINTER(ulong),
                                           ctypes.POINTER(ulong), ctypes.POINTER(ctypes.c_void_p)]
        lib.XGetWindowAttributes.argtypes = [voidp, ulong, ctypes.c_void_p]
        lib.XKeysymToKeycode.restype, lib.XKeysymToKeycode.argtypes = ctypes.c_ubyte, [voidp, ulong]
        lib.XConnectionNumber.argtypes = [voidp]
        lib.XPending.argtypes = [voidp]
        lib.XNextEvent.argtypes = [voidp, ctypes.c_void_p]
        lib.XGetEventData.argtypes = [voidp, ctypes.c_void_p]
        lib.XFreeEventData.argtypes = [voidp, ctypes.c_void_p]
        lib.XQueryExtension.argtypes = [voidp, ctypes.c_char_p, ctypes.POINTER(cint), ctypes.POINTER(cint),
                                        ctypes.POINTER(cint)]
        lib._carlegid_typed = True
    return lib


def _xtst():
    lib = _lib("Xtst", "libXtst.so.6")
    if not getattr(lib, "_carlegid_typed", False):
        lib.XTestFakeKeyEvent.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_int, ctypes.c_ulong]
        lib.XTestFakeButtonEvent.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_int, ctypes.c_ulong]
        lib._carlegid_typed = True
    return lib


_ERROR_HANDLER_TYPE = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p)


@_ERROR_HANDLER_TYPE
def _ignore_error(_display, _event) -> int:
    return 0                                              # a window that vanished meanwhile: the call just fails


class _Connection:
    """One short connection, the private error handler during it (the previous one restored on close)."""

    def __init__(self):
        if not os.environ.get("DISPLAY"):
            raise X11Unavailable("no X display here (DISPLAY is not set)")
        self.x11 = _x11()
        self.x11.XSetErrorHandler.restype = ctypes.c_void_p
        self.x11.XSetErrorHandler.argtypes = [ctypes.c_void_p]
        _LOCK.acquire()
        self.previous = self.x11.XSetErrorHandler(ctypes.cast(_ignore_error, ctypes.c_void_p))
        self.display = self.x11.XOpenDisplay(None)
        if not self.display:
            self._restore()
            raise X11Unavailable("the X display refused the connection")

    def _restore(self) -> None:
        self.x11.XSetErrorHandler(self.previous)
        _LOCK.release()

    def __enter__(self) -> "_Connection":
        return self

    def __exit__(self, *_exc) -> None:
        try:
            self.x11.XCloseDisplay(self.display)
        finally:
            self._restore()

    @property
    def root(self) -> int:
        return self.x11.XDefaultRootWindow(self.display)


def available() -> str:
    try:
        with _Connection():
            return ""
    except X11Unavailable as exc:
        return str(exc)


# --------------------------------------------------------------------------- #
# Held inputs and their release (DESK-03)
# --------------------------------------------------------------------------- #

def _held(connection: _Connection) -> tuple[list[int], list[int]]:
    keys = ctypes.create_string_buffer(32)
    connection.x11.XQueryKeymap(connection.display, keys)
    keycodes = [index * 8 + bit for index in range(32) for bit in range(8) if keys.raw[index] >> bit & 1]
    root_return, child = ctypes.c_ulong(), ctypes.c_ulong()
    root_x, root_y, win_x, win_y = ctypes.c_int(), ctypes.c_int(), ctypes.c_int(), ctypes.c_int()
    mask = ctypes.c_uint()
    connection.x11.XQueryPointer(connection.display, connection.root, ctypes.byref(root_return), ctypes.byref(child),
                                 ctypes.byref(root_x), ctypes.byref(root_y), ctypes.byref(win_x), ctypes.byref(win_y),
                                 ctypes.byref(mask))
    buttons = [button for button, bit in BUTTON_MASKS.items() if mask.value & bit]
    return keycodes, buttons


def held() -> tuple[list[int], list[int]]:
    with _Connection() as connection:
        return _held(connection)


def release_held(rounds: int = 3, settle_s: float = 0.01) -> tuple[list[int], list[int]]:
    """Releases every held key and button; looks again (a request of a killed input program the server was still
    reading) up to `rounds` times. Returns all the (keycodes, buttons) it released."""
    xtst = _xtst()
    released_keys: list[int] = []
    released_buttons: list[int] = []
    with _Connection() as connection:
        for attempt in range(max(1, rounds)):
            connection.x11.XSync(connection.display, 0)
            keys, buttons = _held(connection)
            if not keys and not buttons:
                break
            for button in buttons:
                xtst.XTestFakeButtonEvent(connection.display, button, 0, 0)
            for keycode in keys:
                xtst.XTestFakeKeyEvent(connection.display, keycode, 0, 0)
            connection.x11.XSync(connection.display, 0)
            released_keys += [key for key in keys if key not in released_keys]
            released_buttons += [button for button in buttons if button not in released_buttons]
            if attempt + 1 < rounds:
                time.sleep(settle_s)
    return released_keys, released_buttons


# --------------------------------------------------------------------------- #
# The window under a point (DESK-GATE's identity of a pixel target)
# --------------------------------------------------------------------------- #

class _Attributes(ctypes.Structure):
    _fields_ = [("x", ctypes.c_int), ("y", ctypes.c_int), ("width", ctypes.c_int), ("height", ctypes.c_int),
                ("border_width", ctypes.c_int), ("depth", ctypes.c_int), ("visual", ctypes.c_void_p),
                ("root", ctypes.c_ulong), ("class_", ctypes.c_int), ("bit_gravity", ctypes.c_int),
                ("win_gravity", ctypes.c_int), ("backing_store", ctypes.c_int), ("backing_planes", ctypes.c_ulong),
                ("backing_pixel", ctypes.c_ulong), ("save_under", ctypes.c_int), ("colormap", ctypes.c_ulong),
                ("map_installed", ctypes.c_int), ("map_state", ctypes.c_int), ("all_event_masks", ctypes.c_long),
                ("your_event_mask", ctypes.c_long), ("do_not_propagate_mask", ctypes.c_long),
                ("override_redirect", ctypes.c_int), ("screen", ctypes.c_void_p)]


@dataclass(frozen=True)
class WindowInfo:
    window: int
    title: str
    app: str                                  # WM_CLASS class (the program)
    pid: int | None
    x: int
    y: int
    width: int
    height: int


def _property(connection: _Connection, window: int, name: str, limit: int = 1024) -> bytes:
    atom = connection.x11.XInternAtom(connection.display, name.encode(), 1)
    if not atom:
        return b""
    kind, fmt, count, after = ctypes.c_ulong(), ctypes.c_int(), ctypes.c_ulong(), ctypes.c_ulong()
    data = ctypes.c_void_p()
    status = connection.x11.XGetWindowProperty(connection.display, window, atom, 0, limit, 0, 0, ctypes.byref(kind),
                                               ctypes.byref(fmt), ctypes.byref(count), ctypes.byref(after),
                                               ctypes.byref(data))
    if status != 0 or not data.value:
        return b""
    try:
        if fmt.value == 32:                          # 32-bit items are C longs in Xlib's answer
            return ctypes.string_at(data.value, count.value * ctypes.sizeof(ctypes.c_long))
        return ctypes.string_at(data.value, count.value * (fmt.value // 8))
    finally:
        connection.x11.XFree(data)


def _children(connection: _Connection, window: int) -> list[int]:
    root, parent = ctypes.c_ulong(), ctypes.c_ulong()
    children, count = ctypes.POINTER(ctypes.c_ulong)(), ctypes.c_uint()
    if not connection.x11.XQueryTree(connection.display, window, ctypes.byref(root), ctypes.byref(parent),
                                     ctypes.byref(children), ctypes.byref(count)):
        return []
    try:
        return [children[index] for index in range(count.value)]
    finally:
        if children:
            connection.x11.XFree(children)


def _attributes(connection: _Connection, window: int) -> _Attributes | None:
    ink = sys.modules.get("engine.tools.desktop.overlay")          # DESK-05: its windows are never a target nor a cover
    if ink is not None and window in ink.ink_windows():
        return None
    attributes = _Attributes()
    if not connection.x11.XGetWindowAttributes(connection.display, window, ctypes.byref(attributes)):
        return None
    return attributes


def _describe(connection: _Connection, window: int, box: _Attributes) -> WindowInfo | None:
    """The window or, under a reparenting window manager's frame, its client (the first child with a title)."""
    for candidate in [window] + _children(connection, window)[::-1]:
        title = _property(connection, candidate, "_NET_WM_NAME") or _property(connection, candidate, "WM_NAME")
        klass = _property(connection, candidate, "WM_CLASS")
        if not title and not klass:
            continue
        pid_raw = _property(connection, candidate, "_NET_WM_PID")
        pid = int.from_bytes(pid_raw[:ctypes.sizeof(ctypes.c_long)], "little") if pid_raw else None
        parts = [part.decode("utf-8", "replace") for part in klass.split(b"\0") if part]
        return WindowInfo(window=candidate, title=title.decode("utf-8", "replace").rstrip("\0"),
                          app=(parts[-1] if parts else ""), pid=pid, x=box.x, y=box.y, width=box.width,
                          height=box.height)
    return None


def window_at(x: int, y: int) -> WindowInfo | None:
    """The top-most mapped top-level window containing the point (stacking order of the root's children)."""
    with _Connection() as connection:
        for window in reversed(_children(connection, connection.root)):
            box = _attributes(connection, window)
            if box is None or box.map_state != 2:            # IsViewable
                continue
            if box.x <= x < box.x + box.width and box.y <= y < box.y + box.height:
                return _describe(connection, window, box)
    return None


def focused_window() -> WindowInfo | None:
    """The top-level window holding the keyboard focus (where typing and keys land)."""
    with _Connection() as connection:
        connection.x11.XGetInputFocus.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong),
                                                  ctypes.POINTER(ctypes.c_int)]
        focus, revert = ctypes.c_ulong(), ctypes.c_int()
        connection.x11.XGetInputFocus(connection.display, ctypes.byref(focus), ctypes.byref(revert))
        window = focus.value
        if window in (0, 1, connection.root):            # None, PointerRoot, the root: no window has it
            return None
        for _ in range(8):                               # up to the root's child (the top-level window)
            root, parent = ctypes.c_ulong(), ctypes.c_ulong()
            children, count = ctypes.POINTER(ctypes.c_ulong)(), ctypes.c_uint()
            if not connection.x11.XQueryTree(connection.display, window, ctypes.byref(root), ctypes.byref(parent),
                                             ctypes.byref(children), ctypes.byref(count)):
                return None
            if children:
                connection.x11.XFree(children)
            if parent.value in (0, connection.root):
                break
            window = parent.value
        box = _attributes(connection, window)
        return _describe(connection, window, box) if box is not None else None


# --------------------------------------------------------------------------- #
# Where a window's own coordinates start, where the pointer is (DESK-07, DESK-04, DESK-08)
# --------------------------------------------------------------------------- #

def origin(window: int) -> tuple[int, int] | None:
    """The screen position of the window's own (0, 0): accessibility boxes relative to a window (GTK 4) are placed
    on the screen from here, under a window manager's frame too. None when the window is gone."""
    with _Connection() as connection:
        lib = connection.x11
        lib.XTranslateCoordinates.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_int,
                                              ctypes.c_int, ctypes.POINTER(ctypes.c_int), ctypes.POINTER(ctypes.c_int),
                                              ctypes.POINTER(ctypes.c_ulong)]
        x, y, child = ctypes.c_int(), ctypes.c_int(), ctypes.c_ulong()
        if not lib.XTranslateCoordinates(connection.display, window, connection.root, 0, 0, ctypes.byref(x),
                                         ctypes.byref(y), ctypes.byref(child)):
            return None
        return x.value, y.value


def pointer() -> tuple[int, int]:
    """Where the pointer is now (Background mode proves it never moved)."""
    with _Connection() as connection:
        root_return, child = ctypes.c_ulong(), ctypes.c_ulong()
        root_x, root_y, win_x, win_y = ctypes.c_int(), ctypes.c_int(), ctypes.c_int(), ctypes.c_int()
        mask = ctypes.c_uint()
        connection.x11.XQueryPointer(connection.display, connection.root, ctypes.byref(root_return),
                                     ctypes.byref(child), ctypes.byref(root_x), ctypes.byref(root_y),
                                     ctypes.byref(win_x), ctypes.byref(win_y), ctypes.byref(mask))
        return root_x.value, root_y.value


PROPERTY_CHANGE_MASK = 1 << 22
PROPERTY_NOTIFY = 28


class _PropertyEvent(ctypes.Structure):
    _fields_ = [("type", ctypes.c_int), ("serial", ctypes.c_ulong), ("send_event", ctypes.c_int),
                ("display", ctypes.c_void_p), ("window", ctypes.c_ulong), ("atom", ctypes.c_ulong),
                ("time", ctypes.c_ulong), ("state", ctypes.c_int), ("pad", ctypes.c_long * 24)]


def fence() -> int:
    """The X server's own time (ms) once it has handled every request it had already received, a killed input
    program's included: a round trip, then a property change on a private unmapped window whose notify carries the
    server's time (DESK-03: the stop is acknowledged only after this, and an input stamped later than it would be an
    input after the stop). 0 when the time could not be read."""
    with _Connection() as connection:
        lib = connection.x11
        lib.XCreateSimpleWindow.restype = ctypes.c_ulong
        lib.XCreateSimpleWindow.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_int, ctypes.c_int,
                                            ctypes.c_uint, ctypes.c_uint, ctypes.c_uint, ctypes.c_ulong,
                                            ctypes.c_ulong]
        lib.XSelectInput.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_long]
        lib.XChangeProperty.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_ulong,
                                        ctypes.c_int, ctypes.c_int, ctypes.c_char_p, ctypes.c_int]
        lib.XWindowEvent.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_long, ctypes.c_void_p]
        lib.XDestroyWindow.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
        lib.XSync(connection.display, 0)
        window = lib.XCreateSimpleWindow(connection.display, connection.root, 0, 0, 1, 1, 0, 0, 0)
        if not window:
            return 0
        try:
            lib.XSelectInput(connection.display, window, PROPERTY_CHANGE_MASK)
            atom = lib.XInternAtom(connection.display, b"_CARLEGID_FENCE", 0)
            lib.XChangeProperty(connection.display, window, atom, 19, 32, 0, b"", 0)   # XA_INTEGER, replace, empty
            lib.XSync(connection.display, 0)
            event = _PropertyEvent()
            lib.XWindowEvent(connection.display, window, PROPERTY_CHANGE_MASK, ctypes.byref(event))
            return int(event.time) if event.type == PROPERTY_NOTIFY else 0
        finally:
            lib.XDestroyWindow(connection.display, window)
            lib.XSync(connection.display, 0)


def keysym_for(char: str) -> int:
    """The X keysym of one character: Latin-1 keysyms are the code point, every other character U+XXXX."""
    point = ord(char)
    return point if 0x20 <= point <= 0x7E or 0xA0 <= point <= 0xFF else 0x01000000 + point


def _keymap_calls(lib) -> None:
    lib.XDisplayKeycodes.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_int), ctypes.POINTER(ctypes.c_int)]
    lib.XGetKeyboardMapping.restype = ctypes.POINTER(ctypes.c_ulong)
    lib.XGetKeyboardMapping.argtypes = [ctypes.c_void_p, ctypes.c_ubyte, ctypes.c_int, ctypes.POINTER(ctypes.c_int)]
    lib.XChangeKeyboardMapping.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.POINTER(ctypes.c_ulong),
                                           ctypes.c_int]


def _symbols(connection: _Connection) -> dict[int, tuple[int, ...]]:
    """Every keycode's keysyms on the server's map now."""
    lib = connection.x11
    low, high, per = ctypes.c_int(), ctypes.c_int(), ctypes.c_int()
    lib.XDisplayKeycodes(connection.display, ctypes.byref(low), ctypes.byref(high))
    count = high.value - low.value + 1
    table = lib.XGetKeyboardMapping(connection.display, low.value, count, ctypes.byref(per))
    if not table:
        return {}
    try:
        return {low.value + index: tuple(table[index * per.value + level] for level in range(per.value))
                for index in range(count)}
    finally:
        lib.XFree(table)


def bind_keysyms(pairs: list[tuple[int, int]]) -> dict[int, tuple[int, int]]:
    """Binds each (lower, upper) keysym pair the keyboard map lacks to a keycode that has no symbol at all; returns
    {keycode: pair} of what it bound (a pair already on the map is left alone). A keycode in use is never touched."""
    with _Connection() as connection:
        lib = connection.x11
        _keymap_calls(lib)
        wanted = [pair for pair in pairs if not any(lib.XKeysymToKeycode(connection.display, sym) for sym in pair)]
        if not wanted:
            return {}
        free = sorted((code for code, symbols in _symbols(connection).items() if not any(symbols)), reverse=True)
        bound = {}
        for pair, keycode in zip(wanted, free):        # from the top: the keys a keyboard is least likely to have
            lib.XChangeKeyboardMapping(connection.display, keycode, 2, (ctypes.c_ulong * 2)(*pair), 1)
            bound[keycode] = pair
        lib.XSync(connection.display, 0)
        return bound


def unbind_keycodes(bound: dict[int, tuple[int, int]]) -> list[int]:
    """Gives back each keycode bind_keysyms() took, ONLY where it still carries exactly the pair bound there (another
    X server on the same display name, or a change by someone else: left alone). Returns the keycodes given back."""
    if not bound:
        return []
    with _Connection() as connection:
        lib = connection.x11
        _keymap_calls(lib)
        now = _symbols(connection)
        mine = [code for code, pair in bound.items()          # the server repeats the pair in a second group
                if now.get(code, ())[:2] == tuple(pair) and set(now[code][2:]) <= {0, *pair}]
        for keycode in mine:
            lib.XChangeKeyboardMapping(connection.display, keycode, 2, (ctypes.c_ulong * 2)(0, 0), 1)
        lib.XSync(connection.display, 0)
        return mine


def xinput2() -> bool:
    """The XInput2 extension is there (the physical devices can be told from synthetic input: DESK-04's Direct)."""
    with _Connection() as connection:
        opcode, event, error = ctypes.c_int(), ctypes.c_int(), ctypes.c_int()
        return bool(connection.x11.XQueryExtension(connection.display, b"XInputExtension", ctypes.byref(opcode),
                                                   ctypes.byref(event), ctypes.byref(error)))


# --------------------------------------------------------------------------- #
# Double Escape (DESK-03): XInput2 raw key events, only Escape compared
# --------------------------------------------------------------------------- #

class _EventMask(ctypes.Structure):
    _fields_ = [("deviceid", ctypes.c_int), ("mask_len", ctypes.c_int), ("mask", ctypes.POINTER(ctypes.c_ubyte))]


class _Cookie(ctypes.Structure):
    _fields_ = [("type", ctypes.c_int), ("serial", ctypes.c_ulong), ("send_event", ctypes.c_int),
                ("display", ctypes.c_void_p), ("extension", ctypes.c_int), ("evtype", ctypes.c_int),
                ("cookie", ctypes.c_uint), ("data", ctypes.c_void_p)]


class _RawEvent(ctypes.Structure):
    _fields_ = [("type", ctypes.c_int), ("serial", ctypes.c_ulong), ("send_event", ctypes.c_int),
                ("display", ctypes.c_void_p), ("extension", ctypes.c_int), ("evtype", ctypes.c_int),
                ("time", ctypes.c_ulong), ("deviceid", ctypes.c_int), ("sourceid", ctypes.c_int),
                ("detail", ctypes.c_int), ("flags", ctypes.c_int)]


class DoubleEscape:
    """Two Escape presses within `window_s` (Freefall's and Skydive's gesture): pure logic, any clock."""

    def __init__(self, window_s: float = 1.0):
        self.window_s = window_s
        self.last: float | None = None

    def press(self, at: float) -> bool:
        if self.last is not None and 0 <= at - self.last <= self.window_s:
            self.last = None
            return True
        self.last = at
        return False


class EscapeWatcher:
    """A thread listening to the raw key presses of the X server's root window while a desktop session runs: ONLY the
    Escape keycode is compared; two within a second call on_stop(). stop() ends it. No key is ever kept."""

    def __init__(self, on_stop: Callable[[], None], window_s: float = 1.0):
        self.on_stop = on_stop
        self.gesture = DoubleEscape(window_s)
        self._quit = threading.Event()
        self._thread: threading.Thread | None = None
        self._ready = threading.Event()
        self.error = ""

    def start(self, timeout_s: float = 2.0) -> bool:
        self._thread = threading.Thread(target=self._run, name="desk-double-escape", daemon=True)
        self._thread.start()
        self._ready.wait(timeout_s)
        return not self.error

    def stop(self) -> None:
        self._quit.set()
        if self._thread is not None and self._thread is not threading.current_thread():
            self._thread.join(2.0)

    def _run(self) -> None:
        if not os.environ.get("DISPLAY"):
            self.error = "no X display here"
            self._ready.set()
            return
        try:
            x11 = _x11()
            xi = _lib("Xi", "libXi.so.6")
        except X11Unavailable as exc:
            self.error = str(exc)
            self._ready.set()
            return
        xi.XISelectEvents.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.POINTER(_EventMask), ctypes.c_int]
        display = x11.XOpenDisplay(None)
        if not display:
            self.error = "the X display refused the connection"
            self._ready.set()
            return
        try:
            opcode, event, error = ctypes.c_int(), ctypes.c_int(), ctypes.c_int()
            if not x11.XQueryExtension(display, b"XInputExtension", ctypes.byref(opcode), ctypes.byref(event),
                                       ctypes.byref(error)):
                self.error = "the X server has no XInput2"
                return
            escape = x11.XKeysymToKeycode(display, XK_ESCAPE)
            bits = (ctypes.c_ubyte * 4)()
            bits[XI_RAW_KEY_PRESS >> 3] |= 1 << (XI_RAW_KEY_PRESS & 7)
            mask = _EventMask(1, 4, bits)                 # XIAllMasterDevices
            xi.XISelectEvents(display, x11.XDefaultRootWindow(display), ctypes.byref(mask), 1)
            x11.XFlush(display)
            self._ready.set()
            buffer = (ctypes.c_long * 24)()
            fd = x11.XConnectionNumber(display)
            while not self._quit.is_set():
                if not x11.XPending(display):
                    select.select([fd], [], [], 0.05)
                    continue
                x11.XNextEvent(display, buffer)
                cookie = _Cookie.from_buffer(buffer)
                if cookie.type != GENERIC_EVENT or cookie.extension != opcode.value:
                    continue
                if not x11.XGetEventData(display, ctypes.byref(cookie)):
                    continue
                try:
                    if cookie.evtype == XI_RAW_KEY_PRESS and cookie.data:
                        is_escape = _RawEvent.from_address(cookie.data).detail == escape
                    else:
                        is_escape = False
                finally:
                    x11.XFreeEventData(display, ctypes.byref(cookie))
                if is_escape and self.gesture.press(time.monotonic()):
                    try:
                        self.on_stop()
                    except Exception:                     # the stop path never ends the watcher
                        pass
        finally:
            self._ready.set()
            x11.XCloseDisplay(display)
