"""
The engine's own emergency release for carlegid-deskd (docs/DESKD.md, "Failure modes"): when the helper hangs or
dies, the engine kills it (so it can send nothing more) and undoes everything on ITS OWN X connection, opened when
the helper started (so it costs nothing at stop time), from the held page the helper keeps in shared memory:

  1. every held key / button released, the most recent press first (XTestFakeKeyEvent / XTestFakeButtonEvent);
  2. a sweep: the keys still down in the server's keymap that the helper ever pressed, the buttons it ever held;
  3. the scratch keycodes that still hold the helper's keysyms given back;
  4. XSync, so the server has PROCESSED all of it; repeated at +20 ms and +60 ms (a killed writer's requests can
     still sit in the server's socket buffer).

Xlib through ctypes (libX11 + libXtst, present wherever X11 is): no new dependency. Xlib's default error and I/O
error handlers EXIT the process: this module chains its own handlers (other displays keep theirs) and refuses to
open a display at all when libX11 lacks XSetIOErrorExitHandler (1.7+), so a broken display can never end the engine.
Releasing a key that is not down changes nothing and reaches no application (verified in Xvfb, docs/DESKD.md §7.3).
"""

from __future__ import annotations

import ctypes
import ctypes.util
import threading
import time

from engine.tools.desktop.deskd_proto import KIND_KEY, PageView

SWEEP_AGAIN_MS = (20, 60)

_ERROR_HANDLER = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p)
_IO_HANDLER = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p)
_IO_EXIT_HANDLER = ctypes.CFUNCTYPE(None, ctypes.c_void_p, ctypes.c_void_p)
_LIBS: dict = {}
_OURS: set[int] = set()                     # our displays: their errors are swallowed, others' go to the old handler
_LOCK = threading.Lock()


def _libraries():
    if "x11" not in _LIBS:
        x11 = ctypes.CDLL(ctypes.util.find_library("X11") or "libX11.so.6")
        xtst = ctypes.CDLL(ctypes.util.find_library("Xtst") or "libXtst.so.6")
        x11.XOpenDisplay.restype = ctypes.c_void_p
        x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
        x11.XCloseDisplay.argtypes = [ctypes.c_void_p]
        x11.XSync.argtypes = [ctypes.c_void_p, ctypes.c_int]
        x11.XFlush.argtypes = [ctypes.c_void_p]
        x11.XQueryKeymap.argtypes = [ctypes.c_void_p, ctypes.c_char_p]
        x11.XGetKeyboardMapping.restype = ctypes.POINTER(ctypes.c_ulong)
        x11.XGetKeyboardMapping.argtypes = [ctypes.c_void_p, ctypes.c_ubyte, ctypes.c_int, ctypes.POINTER(ctypes.c_int)]
        x11.XChangeKeyboardMapping.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int,
                                               ctypes.POINTER(ctypes.c_ulong), ctypes.c_int]
        x11.XFree.argtypes = [ctypes.c_void_p]
        x11.XSetErrorHandler.restype = ctypes.c_void_p
        x11.XSetErrorHandler.argtypes = [ctypes.c_void_p]
        x11.XSetIOErrorHandler.restype = ctypes.c_void_p
        x11.XSetIOErrorHandler.argtypes = [ctypes.c_void_p]
        xtst.XTestFakeKeyEvent.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_int, ctypes.c_ulong]
        xtst.XTestFakeButtonEvent.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_int, ctypes.c_ulong]
        _LIBS.update(x11=x11, xtst=xtst)
        _install_handlers(x11)
    return _LIBS["x11"], _LIBS["xtst"]


def _install_handlers(x11) -> None:
    previous_error = x11.XSetErrorHandler(None)
    previous_io = x11.XSetIOErrorHandler(None)
    chained_error = _ERROR_HANDLER(previous_error) if previous_error else None
    chained_io = _IO_HANDLER(previous_io) if previous_io else None

    def on_error(display, event) -> int:
        if display in _OURS or chained_error is None:
            return 0
        return chained_error(display, event)

    def on_io(display) -> int:
        if display in _OURS or chained_io is None:
            return 0                              # ours: the exit handler below keeps the process alive
        return chained_io(display)

    _LIBS["handlers"] = (_ERROR_HANDLER(on_error), _IO_HANDLER(on_io), _IO_EXIT_HANDLER(lambda _d, _u: None))
    x11.XSetErrorHandler(ctypes.cast(_LIBS["handlers"][0], ctypes.c_void_p))
    x11.XSetIOErrorHandler(ctypes.cast(_LIBS["handlers"][1], ctypes.c_void_p))


class XlibFallback:
    """One idle X connection kept for the emergency release; every call is safe after the display died."""

    def __init__(self, display: str):
        self.display_name = display
        self.dpy = None
        self.lock = threading.Lock()
        self.sweeps_done = 0

    @staticmethod
    def available() -> bool:
        try:
            x11, _ = _libraries()
        except OSError:
            return False
        return hasattr(x11, "XSetIOErrorExitHandler")

    def open(self) -> bool:
        if not self.available():
            return False                          # an old libX11 would exit() the engine on a lost display
        x11, _ = _libraries()
        with _LOCK:
            dpy = x11.XOpenDisplay(self.display_name.encode())
            if not dpy:
                return False
            _OURS.add(dpy)
            x11.XSetIOErrorExitHandler.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
            x11.XSetIOErrorExitHandler(dpy, ctypes.cast(_LIBS["handlers"][2], ctypes.c_void_p), None)
        self.dpy = dpy
        return True

    def close(self) -> None:
        with self.lock:
            if self.dpy:
                x11, _ = _libraries()
                x11.XCloseDisplay(self.dpy)
                _OURS.discard(self.dpy)
                self.dpy = None

    def release(self, page: PageView) -> int:
        """Steps 1-4 once (the caller schedules the repeats). Returns the releases sent."""
        with self.lock:
            if not self.dpy:
                return 0
            x11, xtst = _libraries()
            dpy, sent = self.dpy, 0
            for kind, code in page.held:
                if kind == KIND_KEY:
                    xtst.XTestFakeKeyEvent(dpy, code, 0, 0)
                else:
                    xtst.XTestFakeButtonEvent(dpy, code, 0, 0)
                sent += 1
            keymap = ctypes.create_string_buffer(32)
            x11.XQueryKeymap(dpy, keymap)
            down = {code for code in range(8, 256) if keymap.raw[code // 8] & (1 << (code % 8))}
            for code in sorted(down & set(page.touched_keys)):
                xtst.XTestFakeKeyEvent(dpy, code, 0, 0)
                sent += 1
            for button in page.touched_buttons:
                xtst.XTestFakeButtonEvent(dpy, button, 0, 0)
                sent += 1
            self._restore_scratch(x11, dpy, page)
            x11.XSync(dpy, 0)
            self.sweeps_done += 1
            return sent

    @staticmethod
    def _restore_scratch(x11, dpy, page: PageView) -> None:
        for keycode, keysym in page.scratch:
            per = ctypes.c_int(0)
            syms = x11.XGetKeyboardMapping(dpy, keycode, 1, ctypes.byref(per))
            if not syms:
                continue
            still_ours = per.value > 0 and syms[0] == keysym
            x11.XFree(syms)
            if still_ours:
                empty = (ctypes.c_ulong * per.value)()
                x11.XChangeKeyboardMapping(dpy, keycode, per.value, empty, 1)

    def release_and_repeat(self, read_page) -> int:
        """The release now, then again at +20 ms and +60 ms in the background (read_page() each time)."""
        sent = self.release(read_page())

        def again() -> None:
            started = time.monotonic()
            for delay_ms in SWEEP_AGAIN_MS:
                time.sleep(max(0.0, started + delay_ms / 1000 - time.monotonic()))
                self.release(read_page())
        threading.Thread(target=again, name="deskd-resweep", daemon=True).start()
        return sent
