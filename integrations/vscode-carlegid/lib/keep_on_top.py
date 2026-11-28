"""
CarlEgid's companion window kept over every other window on Linux (the owner, 2026-11-21: "la finestra non resta in
primo piano"). Chrome draws it through X11 (XWayland under a Wayland session: --ozone-platform=x11, src/companion.js),
where the window manager honours the EWMH request _NET_WM_STATE_ABOVE (GNOME's mutter, KDE's KWin, Xfwm...); a native
Wayland window cannot ask for it. Standard library only (ctypes on libX11): nothing to install.

    python3 keep_on_top.py --class carlegid-companion [--wait 20] [--raise-only]

  finds the window whose WM_CLASS names that class (Chrome's --class), waits for it up to --wait seconds, asks the
  window manager to keep it above the others and brings it to the front; --raise-only: only an existing window is
  brought to the front (exit 0), none found: exit 3. Exit 2: no X server or libX11.
"""

from __future__ import annotations

import argparse
import ctypes
import ctypes.util
import sys
import time

SUBSTRUCTURE = (1 << 19) | (1 << 20)          # SubstructureNotifyMask | SubstructureRedirectMask
CLIENT_MESSAGE = 33
ADD = 1


class ClientMessage(ctypes.Structure):
    _fields_ = [("type", ctypes.c_int), ("serial", ctypes.c_ulong), ("send_event", ctypes.c_int),
                ("display", ctypes.c_void_p), ("window", ctypes.c_ulong), ("message_type", ctypes.c_ulong),
                ("format", ctypes.c_int), ("data", ctypes.c_long * 5)]


class Event(ctypes.Union):
    _fields_ = [("client", ClientMessage), ("pad", ctypes.c_long * 24)]


class ClassHint(ctypes.Structure):
    _fields_ = [("name", ctypes.c_void_p), ("klass", ctypes.c_void_p)]


def _x11():
    name = ctypes.util.find_library("X11")
    if not name:
        return None
    x = ctypes.cdll.LoadLibrary(name)
    x.XOpenDisplay.restype = ctypes.c_void_p
    x.XOpenDisplay.argtypes = [ctypes.c_char_p]
    x.XDefaultRootWindow.restype = ctypes.c_ulong
    x.XDefaultRootWindow.argtypes = [ctypes.c_void_p]
    x.XInternAtom.restype = ctypes.c_ulong
    x.XInternAtom.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int]
    x.XGetWindowProperty.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_long, ctypes.c_long,
                                     ctypes.c_int, ctypes.c_ulong, ctypes.POINTER(ctypes.c_ulong),
                                     ctypes.POINTER(ctypes.c_int), ctypes.POINTER(ctypes.c_ulong),
                                     ctypes.POINTER(ctypes.c_ulong), ctypes.POINTER(ctypes.c_void_p)]
    x.XGetClassHint.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.POINTER(ClassHint)]
    x.XSendEvent.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_int, ctypes.c_long, ctypes.POINTER(Event)]
    x.XFlush.argtypes = [ctypes.c_void_p]
    x.XFree.argtypes = [ctypes.c_void_p]
    x.XCloseDisplay.argtypes = [ctypes.c_void_p]
    return x


def _windows(x, display, root) -> list[int]:
    """The managed top-level windows (_NET_CLIENT_LIST of the window manager)."""
    kind, fmt, count, after, data = ctypes.c_ulong(), ctypes.c_int(), ctypes.c_ulong(), ctypes.c_ulong(), ctypes.c_void_p()
    atom = x.XInternAtom(display, b"_NET_CLIENT_LIST", 0)
    if x.XGetWindowProperty(display, root, atom, 0, 4096, 0, 33, ctypes.byref(kind), ctypes.byref(fmt),
                            ctypes.byref(count), ctypes.byref(after), ctypes.byref(data)) != 0 or not data.value:
        return []
    found = list(ctypes.cast(data, ctypes.POINTER(ctypes.c_ulong))[:count.value])
    x.XFree(data)
    return found


def _class_of(x, display, window) -> str:
    hint = ClassHint()
    if not x.XGetClassHint(display, window, ctypes.byref(hint)):
        return ""
    parts = [part for part in (hint.name, hint.klass) if part]
    names = " ".join(ctypes.string_at(part).decode("utf-8", "replace") for part in parts)
    for part in parts:
        x.XFree(part)
    return names.lower()


def _message(x, display, root, window, kind: bytes, *values: int) -> None:
    event = Event()
    event.client.type = CLIENT_MESSAGE
    event.client.window = window
    event.client.message_type = x.XInternAtom(display, kind, 0)
    event.client.format = 32
    for index, value in enumerate(values):
        event.client.data[index] = value
    x.XSendEvent(display, root, 0, SUBSTRUCTURE, ctypes.byref(event))


def keep_on_top(x, display, root, window) -> None:
    above = x.XInternAtom(display, b"_NET_WM_STATE_ABOVE", 0)
    _message(x, display, root, window, b"_NET_WM_STATE", ADD, above, 0, 1)
    _message(x, display, root, window, b"_NET_ACTIVE_WINDOW", 2, 0, 0)          # 2: asked by a pager / the user
    x.XFlush(display)


def find(x, display, root, wanted: str) -> int:
    return next((window for window in _windows(x, display, root) if wanted in _class_of(x, display, window)), 0)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--class", dest="klass", default="carlegid-companion")
    parser.add_argument("--wait", type=float, default=20.0)
    parser.add_argument("--raise-only", action="store_true")
    args = parser.parse_args(argv)
    x = _x11()
    display = x.XOpenDisplay(None) if x else None
    if not display:
        return 2
    try:
        root = x.XDefaultRootWindow(display)
        deadline = time.monotonic() + (0 if args.raise_only else args.wait)
        window = find(x, display, root, args.klass.lower())
        while not window and time.monotonic() < deadline:
            time.sleep(0.25)
            window = find(x, display, root, args.klass.lower())
        if not window:
            return 3
        keep_on_top(x, display, root, window)
        return 0
    finally:
        x.XCloseDisplay(display)


if __name__ == "__main__":
    sys.exit(main())
