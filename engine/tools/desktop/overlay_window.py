"""
The overlay's X11 window seen from the engine (DESK-05): overlay_x11.py run by a system Python (pycairo; GTK 3 for the
bar, AyatanaAppIndicator3 for the tray icon), driven by one JSON line per command on its stdin. Imported by overlay.py
only, never at start-up.

  where()     why the window may not run here ("" = it may): desktop_agent.overlay_window "interface" or "gnome", no
              X display, a Wayland desktop (its frames come from the compositor, where withdrawing an XWayland window
              is not proven to reach the next frame; "xwayland" tries it anyway), no system Python with pycairo. The
              interface's ink works everywhere
  Window      the running program: draw() sends the items and the bar (never waits), hide() waits for the program's
              acknowledgement (the X server synchronised: a frame grabbed after it holds no ink), show() does not; a
              reader thread takes the acknowledgements and the owner's gestures (bar buttons, tray, shortcuts). Its
              stdin closing (the engine gone) ends it
  ensure()    the backend chosen and started once, in a thread (a session's first step never waits for it): on GNOME
              Wayland ("auto") or anywhere on GNOME ("gnome") CarlEgid's own GNOME Shell extension when it answers
              (overlay_gnome.py, DESK-D1), else the X11 window where it may run, else none (the interface's ink only,
              as before); the X11 window's windows given to x11.py so a target lookup never finds the ink
"""

from __future__ import annotations

import json
import os
import subprocess
import threading
import time
from collections import deque
from pathlib import Path

PYTHON = os.environ.get("CARLEGID_DESK_GTK_PYTHON", "/usr/bin/python3")
PROGRAM = Path(__file__).with_name("overlay_x11.py")
READY_S = 10.0
WINDOW_MODES = ("auto", "gnome", "xwayland", "interface")
# Its children: X11 only, never the GPU, never on the accessibility bus (the agent never reads its own bar)
CHILD_ENV = {"GDK_BACKEND": "x11", "NO_AT_BRIDGE": "1", "GTK_A11Y": "none", "LIBGL_ALWAYS_SOFTWARE": "1"}


def keys_of(text: str) -> dict[str, str]:
    """ "clear=ctrl+alt+k bar=ctrl+alt+b" -> {"clear": "ctrl+alt+k", "bar": "ctrl+alt+b"} (clear, bar, stop only)."""
    found = {}
    for part in str(text or "").split():
        name, _, combo = part.partition("=")
        if name in ("clear", "bar", "stop") and combo:
            found[name] = combo.lower()
    return found


def where(section, env: dict | None = None) -> str:
    env = os.environ if env is None else env
    mode = str(getattr(section, "overlay_window", "auto") or "auto")
    if mode not in WINDOW_MODES:
        mode = "auto"
    if mode in ("interface", "gnome"):
        return f"desktop_agent.overlay_window is {mode}: no X11 window"
    if not env.get("DISPLAY"):
        return "no X display here"
    if (env.get("WAYLAND_DISPLAY") or env.get("XDG_SESSION_TYPE") == "wayland") and mode != "xwayland":
        return ("a Wayland desktop: the frames come from its compositor, where withdrawing an XWayland window before "
                "a frame is not proven; the CarlEgid interface draws the ink (on GNOME, CarlEgid's GNOME Shell "
                "extension too when installed)")
    if not Path(PYTHON).exists():
        return f"no system Python at {PYTHON} (CARLEGID_DESK_GTK_PYTHON)"
    return ""


class Window:
    def __init__(self, process: subprocess.Popen, on_event):
        self.process, self.on_event = process, on_event
        self.ready = False
        self.info: dict = {}
        self.xids: frozenset[int] = frozenset()
        self._lock = threading.Lock()
        self._seq = 0
        self._acks: dict[int, threading.Event] = {}
        self._sent: dict[int, float] = {}
        self._ready = threading.Event()
        self._showing = False
        self._hidden = False
        self.draw_ms: deque[float] = deque(maxlen=200)      # command sent -> the program's acknowledgement
        self.hide_ms: deque[float] = deque(maxlen=200)
        threading.Thread(target=self._read, name="carlegid-overlay-reader", daemon=True).start()

    @classmethod
    def start(cls, options: dict, on_event, env: dict | None = None) -> "Window":
        child = {**(os.environ if env is None else env), **CHILD_ENV}
        process = subprocess.Popen([PYTHON, "-I", str(PROGRAM), json.dumps(options)], stdin=subprocess.PIPE,
                                   stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=child, close_fds=True)
        window = cls(process, on_event)
        window._ready.wait(READY_S)
        return window

    # ---- the program's answers
    def _read(self) -> None:
        for line in self.process.stdout:
            try:
                message = json.loads(line)
            except ValueError:
                continue
            if "ready" in message:
                self.info = message
                self.ready = bool(message.get("ready"))
                self.xids = frozenset(int(message.get(name) or 0) for name in ("window", "bar_window")) - {0}
                self._ready.set()
            elif "ack" in message:
                seq = int(message.get("ack") or 0)
                with self._lock:
                    sent = self._sent.pop(seq, None)
                    event = self._acks.pop(seq, None)
                if sent is not None:
                    elapsed = round((time.perf_counter() - sent) * 1000, 3)
                    (self.hide_ms if message.get("op") == "hide" else self.draw_ms).append(elapsed)
                if event is not None:
                    event.set()
            elif "event" in message:
                try:
                    self.on_event(str(message.get("name") or message["event"]))
                except Exception:                           # a gesture never breaks the reader
                    pass
        self.ready = False
        self._ready.set()

    def _send(self, command: dict, wait: float = 0.0) -> bool:
        event = threading.Event() if wait else None
        with self._lock:
            if not self.ready or self.process.poll() is not None:
                return False
            self._seq += 1
            command["seq"] = self._seq
            self._sent[self._seq] = time.perf_counter()
            if event is not None:
                self._acks[self._seq] = event
            try:
                self.process.stdin.write((json.dumps(command, separators=(",", ":")) + "\n").encode())
                self.process.stdin.flush()
            except (BrokenPipeError, OSError, ValueError):
                self.ready = False
                return False
        return event.wait(wait) if event is not None else True

    # ---- commands
    def draw(self, items: list[dict], bar: dict) -> bool:
        self._showing = bool(items) or bool(bar.get("show") and bar.get("lines"))
        return self._send({"op": "draw", "items": items, "bar": bar})

    def hide(self, timeout: float) -> bool:
        self._hidden = True
        return self._send({"op": "hide"}, wait=timeout)

    def show(self) -> bool:
        self._hidden = False
        return self._send({"op": "show"})

    def shows(self) -> bool:
        return self._showing and not self._hidden

    def alive(self) -> bool:
        return self.ready and self.process.poll() is None

    def close(self) -> None:
        self._send({"op": "quit"})
        try:
            self.process.stdin.close()
        except OSError:
            pass
        try:
            self.process.wait(2)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait(2)
        self.ready = False


_STARTING = threading.Lock()


def ensure(settings, board, env: dict | None = None, wait: bool = False) -> None:
    """The screen's ink started for the board where it may run (a thread: never on the step's path): the GNOME Shell
    extension, else the X11 window, else none (the interface's ink)."""
    if board.window is not None and board.window.alive():
        return
    from engine.tools.desktop import overlay_gnome

    section = getattr(settings, "desktop_agent", None)
    shell_why = overlay_gnome.where(section, os.environ if env is None else env)
    why = where(section, env)
    board.x11_why = f"{why}; {shell_why}" if why and shell_why else why
    if (why and shell_why) or not _STARTING.acquire(blocking=False):
        return

    def run() -> None:
        try:
            from engine.tools.desktop import overlay

            if not shell_why:
                link, refused = overlay_gnome.start(os.environ if env is None else env, overlay.window_event)
                if link is not None:
                    board.window, board.x11_why = link, ""
                    board.changed()
                    return
                board.x11_why = f"{why}; {refused}" if why else refused
                if why:
                    return                                  # the interface's ink, as before
            options = {"keys": keys_of(getattr(section, "overlay_keys", "")), "redirect": "auto",
                       "tray": bool(getattr(section, "overlay_tray", True))}
            window = Window.start(options, overlay.window_event, env)
            if window.ready:
                board.window = window
                board.changed()
            else:
                board.x11_why = str(window.info.get("error") or "the overlay window did not start")
                window.close()
        except OSError as exc:
            board.x11_why = f"the overlay window did not start: {exc}"
        finally:
            _STARTING.release()

    thread = threading.Thread(target=run, name="carlegid-overlay-start", daemon=True)
    thread.start()
    if wait:
        thread.join(READY_S + 2)
