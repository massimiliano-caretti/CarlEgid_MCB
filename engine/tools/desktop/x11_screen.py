"""
The screen's layout and a window's place on it, for DESK-06's capture scopes (capture_stream.py), through the system's
own libX11 / libXrandr with ctypes, on x11.py's short private connections (an X error never ends the process).
Imported on use only, never at start-up.

  screen_layout()       the screen's size and its RandR monitors (name, box, size in mm, primary): the monitor scope
                        and the stream's layout generation
  top_levels()          every viewable top-level window with its client's title, program, pid and screen box
  locate_window(id)     a top-level window's box on the screen now, its program and title, and the programs of the
                        windows above it that overlap it (a covered or vanished window ends its capture); None when
                        it is gone or unmapped
"""

from __future__ import annotations

import ctypes
from dataclasses import dataclass

from engine.tools.desktop.x11 import WindowInfo, X11Unavailable, _attributes, _children, _Connection, _describe, _lib

class _MonitorInfo(ctypes.Structure):
    _fields_ = [("name", ctypes.c_ulong), ("primary", ctypes.c_int), ("automatic", ctypes.c_int),
                ("noutput", ctypes.c_int), ("x", ctypes.c_int), ("y", ctypes.c_int), ("width", ctypes.c_int),
                ("height", ctypes.c_int), ("mwidth", ctypes.c_int), ("mheight", ctypes.c_int),
                ("outputs", ctypes.c_void_p)]


@dataclass(frozen=True)
class MonitorInfo:
    name: str
    x: int
    y: int
    width: int
    height: int
    mm_width: int
    mm_height: int
    primary: bool


def _xrandr():
    lib = _lib("Xrandr", "libXrandr.so.2")
    if not getattr(lib, "_carlegid_typed", False):
        lib.XRRGetMonitors.restype = ctypes.POINTER(_MonitorInfo)
        lib.XRRGetMonitors.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_int, ctypes.POINTER(ctypes.c_int)]
        lib.XRRFreeMonitors.argtypes = [ctypes.c_void_p]
        lib._carlegid_typed = True
    return lib


def screen_layout() -> tuple[tuple[int, int], tuple[MonitorInfo, ...]]:
    """((width, height) of the screen, its active RandR monitors). Without RandR 1.5 the whole screen is one monitor
    named "screen"."""
    with _Connection() as connection:
        lib = connection.x11
        lib.XDefaultScreen.argtypes = [ctypes.c_void_p]
        lib.XDisplayWidth.argtypes = lib.XDisplayHeight.argtypes = [ctypes.c_void_p, ctypes.c_int]
        lib.XDisplayWidthMM.argtypes = lib.XDisplayHeightMM.argtypes = [ctypes.c_void_p, ctypes.c_int]
        lib.XGetAtomName.restype, lib.XGetAtomName.argtypes = ctypes.c_void_p, [ctypes.c_void_p, ctypes.c_ulong]
        number = lib.XDefaultScreen(connection.display)
        size = (lib.XDisplayWidth(connection.display, number), lib.XDisplayHeight(connection.display, number))
        whole = (MonitorInfo("screen", 0, 0, size[0], size[1], lib.XDisplayWidthMM(connection.display, number),
                             lib.XDisplayHeightMM(connection.display, number), True),)
        try:
            randr = _xrandr()
        except X11Unavailable:
            return size, whole
        count = ctypes.c_int()
        found = randr.XRRGetMonitors(connection.display, connection.root, 1, ctypes.byref(count))
        if not found:
            return size, whole
        try:
            monitors = []
            for index in range(count.value):
                item = found[index]
                raw = lib.XGetAtomName(connection.display, item.name) if item.name else None
                name = ctypes.string_at(raw).decode("utf-8", "replace") if raw else f"monitor-{index}"
                if raw:
                    lib.XFree(raw)
                monitors.append(MonitorInfo(name, item.x, item.y, item.width, item.height, item.mwidth,
                                            item.mheight, bool(item.primary)))
        finally:
            randr.XRRFreeMonitors(found)
        return size, tuple(monitors) or whole


def top_levels() -> list[WindowInfo]:
    """Every viewable top-level window, bottom of the stack first, with its client's title, program, pid and the
    screen box of the client window (under a reparenting window manager, the frame's child)."""
    found = []
    with _Connection() as connection:
        lib = connection.x11
        lib.XTranslateCoordinates.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_int,
                                              ctypes.c_int, ctypes.POINTER(ctypes.c_int), ctypes.POINTER(ctypes.c_int),
                                              ctypes.POINTER(ctypes.c_ulong)]
        for window in _children(connection, connection.root):
            box = _attributes(connection, window)
            if box is None or box.map_state != 2:
                continue
            info = _describe(connection, window, box)
            if info is None:
                continue
            client = _attributes(connection, info.window) or box
            x, y, child = ctypes.c_int(), ctypes.c_int(), ctypes.c_ulong()
            if not lib.XTranslateCoordinates(connection.display, info.window, connection.root, 0, 0, ctypes.byref(x),
                                             ctypes.byref(y), ctypes.byref(child)):
                continue
            found.append(WindowInfo(info.window, info.title, info.app, info.pid, x.value, y.value, client.width,
                                    client.height))
    return found


def locate_window(window: int) -> tuple[WindowInfo, tuple[str, ...]] | None:
    """(the top-level window's info with its box on the screen now, the programs of the viewable top-level windows
    stacked above it that overlap it). None when it is gone or not viewable (unmapped, minimised)."""
    with _Connection() as connection:
        lib = connection.x11
        lib.XTranslateCoordinates.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_int,
                                              ctypes.c_int, ctypes.POINTER(ctypes.c_int), ctypes.POINTER(ctypes.c_int),
                                              ctypes.POINTER(ctypes.c_ulong)]
        own = _attributes(connection, window)
        if own is None or own.map_state != 2:            # gone, or not IsViewable
            return None
        x, y, child = ctypes.c_int(), ctypes.c_int(), ctypes.c_ulong()
        if not lib.XTranslateCoordinates(connection.display, window, connection.root, 0, 0, ctypes.byref(x),
                                         ctypes.byref(y), ctypes.byref(child)):
            return None
        info = _describe(connection, window, own)
        title, app, pid = (info.title, info.app, info.pid) if info is not None else ("", "", None)
        located = WindowInfo(window, title, app, pid, x.value, y.value, own.width, own.height)
        # the top-level window holding it (itself, or a window manager's frame), then the ones stacked above
        top = window
        for _ in range(8):
            root, parent = ctypes.c_ulong(), ctypes.c_ulong()
            children, count = ctypes.POINTER(ctypes.c_ulong)(), ctypes.c_uint()
            if not lib.XQueryTree(connection.display, top, ctypes.byref(root), ctypes.byref(parent),
                                  ctypes.byref(children), ctypes.byref(count)):
                return None
            if children:
                lib.XFree(children)
            if parent.value in (0, connection.root):
                break
            top = parent.value
        stack = _children(connection, connection.root)
        above = stack[stack.index(top) + 1:] if top in stack else []
        covering = []
        for other in above:
            box = _attributes(connection, other)
            if box is None or box.map_state != 2:
                continue
            if box.x < x.value + own.width and x.value < box.x + box.width and box.y < y.value + own.height \
                    and y.value < box.y + box.height:
                described = _describe(connection, other, box)
                covering.append((described.app or described.title) if described is not None else "unknown")
        return located, tuple(covering)
