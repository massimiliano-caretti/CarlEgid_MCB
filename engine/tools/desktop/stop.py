"""
The priority stop of the desktop agent (DESK-03), independent of the model and of the network: a stop never waits for
an answer, a token or a connection. Imported on use only (a stop, a desktop session), never at start-up.

  release_inputs()   every key and mouse button the input backend may hold is released (X11 / XWayland: XTest
                     release of everything the server holds down, x11.py; ydotool: key-up of the modifiers and button
                     release; pyautogui: keyUp of the modifiers, mouseUp), and nothing is sent after it. Used by TODAY's
                     tools too: an input program killed by a stopped turn or by its time limit (run_xdotool) could leave
                     a key down, repeated by the X server's autorepeat (DESK-00 baseline: 6 of 10 stops)
  StopRecord         one stop's clocks, kept apart: requested (the owner's gesture), ack (the input path stopped:
                     queue emptied, the running input program killed), released (the release events sent and
                     synchronised). "Stopped" shown by an interface is never the real stop: real_stop = released
  StopSwitch         one per desktop: trip(source) from the Stop button, the double Escape, the voice word, the
                     watchdog or the chat's Desktop chip; cancels the registered input tasks, empties the queue,
                     releases the inputs, refuses every further input until the owner re-arms it (no automatic resume)
  Watchdog           the heartbeat of the client and of the engine loop: missed for `timeout_s` -> trip("watchdog")
  is_stop_word()     the local voice words "stop" / "fermati" (and a few equivalents) in a transcript, offline: the
                     existing Vosk recogniser's grammar (wake_word.py) feeds it
  last_stop()        the latest StopRecord of this process; recent() the last few (the bench reads them)
"""

from __future__ import annotations

import asyncio
import os
import re
import sys
import threading
import time
from dataclasses import asdict, dataclass
from typing import Callable

SOURCES = ("button", "double_escape", "voice", "watchdog", "chip", "session_end", "turn_stopped", "timeout",
           "pause")                               # pause: `carlegid desktop pause` / a client's pause (DESK-14)
# Linux input key codes of the modifiers (ydotool) and pyautogui's names: what may stay down after a kill
YDOTOOL_MODIFIERS = (29, 97, 42, 54, 56, 100, 125, 126)
PYAUTOGUI_MODIFIERS = ("shift", "ctrl", "alt", "altright", "win", "command", "option", "shiftright", "ctrlright")
STOP_WORDS = re.compile(r"(?<![^\W_])(stop|stoppa|fermati|ferma|basta|alt|halt|arr[eê]te|stopp)(?![^\W_])",
                        re.IGNORECASE)


@dataclass
class StopRecord:
    source: str
    requested_ns: int
    ack_ns: int | None = None             # the input path stopped (process killed, queue empty, X fenced)
    x_fence_ms: int = 0                   # the X server's time at the fence before the ack (0: not X11 / unread)
    released_ns: int | None = None        # release events sent and synchronised: the real stop
    keys_released: int = 0                # how many keys were still down (never which)
    buttons_released: int = 0
    backend: str = ""
    error: str = ""

    def ack_ms(self) -> float | None:
        return None if self.ack_ns is None else round((self.ack_ns - self.requested_ns) / 1e6, 3)

    def real_stop_ms(self) -> float | None:
        end = self.released_ns if self.released_ns is not None else self.ack_ns
        return None if end is None else round((end - self.requested_ns) / 1e6, 3)

    def as_dict(self) -> dict:
        return {**asdict(self), "ack_ms": self.ack_ms(), "real_stop_ms": self.real_stop_ms()}


_LAST: list[StopRecord] = []
_LAST_LOCK = threading.Lock()
KEEP = 16


def _remember(record: StopRecord) -> None:
    with _LAST_LOCK:
        if record in _LAST:
            _LAST.remove(record)
        _LAST.append(record)
        del _LAST[:-KEEP]


def last_stop() -> StopRecord | None:
    with _LAST_LOCK:
        return _LAST[-1] if _LAST else None


def recent() -> list[StopRecord]:
    """The latest stops of this process, oldest first (at most KEEP)."""
    with _LAST_LOCK:
        return list(_LAST)


# --------------------------------------------------------------------------- #
# Releasing what may be held
# --------------------------------------------------------------------------- #

def _backend() -> str:
    from engine.tools.desktop import backends

    return backends.desktop_backend()


def release_inputs_now(backend: str | None = None) -> tuple[int, int, str]:
    """Blocking: (keys released, buttons released, error). Never raises."""
    from engine.tools.desktop import backends

    backend = backend or _backend()
    try:
        if backend == backends.XDOTOOL:
            from engine.tools.desktop import x11

            keys, buttons = x11.release_held()
            _FENCE_MS[:] = [x11.fence()]                  # the server's time once it has handled everything sent
            return len(keys), len(buttons), ""
        if backend == backends.YDOTOOL:
            import subprocess

            codes = [f"{code}:0" for code in YDOTOOL_MODIFIERS]
            subprocess.run(["ydotool", "key", *codes], capture_output=True, timeout=3)
            subprocess.run(["ydotool", "click", "0x80", "0x81", "0x82"], capture_output=True, timeout=3)  # releases
            return len(codes), 3, ""
        if backend == backends.PYAUTOGUI:
            import pyautogui

            for name in PYAUTOGUI_MODIFIERS:
                try:
                    pyautogui.keyUp(name)
                except Exception:                     # a name this system does not know
                    pass
            for button in ("left", "middle", "right"):
                pyautogui.mouseUp(button=button)
            return len(PYAUTOGUI_MODIFIERS), 3, ""
    except Exception as exc:                          # no X server, ydotoold gone: said, never raised
        return 0, 0, f"{type(exc).__name__}: {exc}"[:200]
    return 0, 0, "no input backend"


async def release_inputs(record: StopRecord | None = None, timeout_s: float = 3.0) -> StopRecord:
    """The release, off the event loop and bounded; the record gets its released time (and is remembered). A record
    without an ack is acknowledged only once the release has synchronised with the X server (see _acknowledge)."""
    record = record or StopRecord(source="turn_stopped", requested_ns=time.monotonic_ns())
    record.backend = _backend()
    try:
        keys, buttons, error = await asyncio.wait_for(asyncio.to_thread(release_inputs_now, record.backend),
                                                      timeout=timeout_s)
    except asyncio.TimeoutError:
        keys, buttons, error = 0, 0, f"the release did not finish within {timeout_s:.0f}s"
    record.keys_released, record.buttons_released, record.error = keys, buttons, error
    _acknowledge(record)
    _remember(record)
    return record


def _acknowledge(record: StopRecord) -> None:
    """The stop is acknowledged (and its release time taken) only AFTER the release: on X11 the release first makes
    the server handle every request it had already received, a killed input program's last keys included, then reads
    the server's time (x11.fence). Acknowledged before that, a key the server was still reading when the program died
    reached the program after "stopped" (DESK-00 X1/X2 under load, 2 to 4 in 100 stops, before and after step 3)."""
    record.x_fence_ms = _FENCE_MS.pop() if _FENCE_MS else 0
    now = time.monotonic_ns()
    if record.ack_ns is None:
        record.ack_ns = now
    record.released_ns = now


# --------------------------------------------------------------------------- #
# The stop switch of one desktop
# --------------------------------------------------------------------------- #

_FENCE_MS: list[int] = []                 # the last release's X fence time (one stop at a time)


class Stopped(Exception):
    """The desktop's stop switch is tripped: no input is sent until the owner re-arms it."""


class StopSwitch:
    """The stop of one desktop. release: how to release what may be held; None = only the releasers the executors
    registered (release_with()): a session whose executor never touched a real input releases nothing real."""

    FINISH_LIMIT_S = 2.0                  # a cancelled input task that has not ended by then: released anyway

    def __init__(self, desktop: str, release: Callable[[], tuple[int, int, str]] | None = None):
        self.desktop = desktop
        self.tripped: StopRecord | None = None
        self._tasks: set[asyncio.Task] = set()
        self._queue: list = []
        self._lock = threading.Lock()
        self._release = release
        self.releasers: list[Callable[[], tuple[int, int, str]]] = []
        self.on_trip: list[Callable[[StopRecord], None]] = []
        self._finished = threading.Event()
        self._pending: set = set()

    # ---- the input path
    def check(self) -> None:
        if self.tripped is not None:
            raise Stopped(f"the desktop was stopped ({self.tripped.source}): nothing is sent until the owner resumes")

    def release_with(self, releaser: Callable[[], tuple[int, int, str]]) -> None:
        if releaser not in self.releasers:
            self.releasers.append(releaser)

    def track(self, task: asyncio.Task) -> asyncio.Task:
        """An input dispatch in flight: a stop cancels it, and releases only once it has ended."""
        self.check()
        with self._lock:
            self._tasks.add(task)
        task.add_done_callback(self._ended)
        return task

    def enqueue(self, item) -> None:
        self.check()
        with self._lock:
            self._queue.append(item)

    def take(self):
        self.check()
        with self._lock:
            return self._queue.pop(0) if self._queue else None

    # ---- the stop
    def trip(self, source: str) -> StopRecord:
        """From any thread, never awaiting anything (no model, no network): the queue emptied, the input tasks
        cancelled; once they have ENDED (the input program killed) the stop is acknowledged and the inputs released.
        A second trip changes nothing."""
        with self._lock:
            if self.tripped is not None:
                return self.tripped
            record = StopRecord(source=source if source in SOURCES else "button", requested_ns=time.monotonic_ns())
            self.tripped = record
            self._queue.clear()
            live = [task for task in self._tasks if not task.done()]
            self._pending = set(live)
        ink = sys.modules.get("engine.tools.desktop.overlay")       # DESK-05: the ink cleared at once, first
        if ink is not None:
            ink.stopped(self.desktop)
        for task in live:
            loop = task.get_loop()
            if loop.is_closed():
                self._ended(task)
                continue
            try:
                running = asyncio.get_running_loop()
            except RuntimeError:
                running = None
            if running is loop:
                task.cancel()
            else:
                loop.call_soon_threadsafe(task.cancel)
        if not live:
            self._finish()
        else:
            timer = threading.Timer(self.FINISH_LIMIT_S, self._finish)
            timer.daemon = True
            timer.start()
        return record

    def _ended(self, task) -> None:
        with self._lock:
            self._tasks.discard(task)
            if self.tripped is None or self._finished.is_set():
                return
            if task not in self._pending:
                return
            self._pending.discard(task)
            last = not self._pending
        if last:
            self._finish()

    def _finish(self) -> None:
        with self._lock:
            if self._finished.is_set() or self.tripped is None:
                return
            self._finished.set()
            record = self.tripped
        results = [releaser() for releaser in ([self._release] if self._release else []) + list(self.releasers)]
        record.keys_released = sum(item[0] for item in results)
        record.buttons_released = sum(item[1] for item in results)
        record.error = "; ".join(item[2] for item in results if item[2])[:300]
        _acknowledge(record)                              # after the release and its X fence, never before
        _remember(record)
        for callback in list(self.on_trip):
            try:
                callback(record)
            except Exception:                         # a listener never keeps the stop from completing
                pass

    async def stop(self, source: str, timeout_s: float = 3.0) -> StopRecord:
        """trip() and wait (off the loop) until the inputs are released."""
        record = self.trip(source)
        await asyncio.to_thread(self._finished.wait, timeout_s)
        return record

    def rearm(self) -> None:
        """Only the local owner, explicitly: never automatic."""
        with self._lock:
            self.tripped = None
            self._finished.clear()
            self._pending = set()


_SWITCHES: dict[str, StopSwitch] = {}           # desktop -> the switch of its running session
_SWITCHES_LOCK = threading.Lock()


def switch_for(desktop: str) -> StopSwitch:
    """The desktop's switch (one per desktop, kept while the process lives: a tripped one stays tripped until the
    owner re-arms it)."""
    with _SWITCHES_LOCK:
        if desktop not in _SWITCHES:
            _SWITCHES[desktop] = StopSwitch(desktop)
        return _SWITCHES[desktop]


def rearm_all() -> None:
    """The local owner resumed (the chat's Desktop chip switched on): every stopped desktop of this process."""
    with _SWITCHES_LOCK:
        switches = list(_SWITCHES.values())
    for switch in switches:
        switch.rearm()


def current_desktop() -> str:
    if os.environ.get("WAYLAND_DISPLAY"):
        return f"wayland{os.environ['WAYLAND_DISPLAY']}"
    if os.environ.get("DISPLAY"):
        return f"x11{os.environ['DISPLAY']}"
    return f"desktop-{os.getuid() if hasattr(os, 'getuid') else 'user'}"


def input_refusal(desktop: str | None = None) -> str:
    """"" = input may go to this desktop; else the stop that holds it (backends.py asks before every input)."""
    with _SWITCHES_LOCK:
        switch = _SWITCHES.get(desktop or current_desktop())
    if switch is not None and switch.tripped is not None:
        return (f"refused: the desktop was stopped ({switch.tripped.source}); nothing is sent until the owner "
                "resumes it")
    return ""


# --------------------------------------------------------------------------- #
# The heartbeat watchdog
# --------------------------------------------------------------------------- #

class Watchdog:
    """Beats from the client (the interface's poll) and the engine; none for `timeout_s` -> the stop."""

    def __init__(self, switch: StopSwitch, timeout_s: float = 5.0, clock: Callable[[], float] = time.monotonic):
        self.switch, self.timeout_s, self.clock = switch, timeout_s, clock
        self.last = clock()
        self._quit = threading.Event()
        self._thread: threading.Thread | None = None

    def beat(self) -> None:
        self.last = self.clock()

    def expired(self) -> bool:
        return self.clock() - self.last > self.timeout_s

    def check(self) -> bool:
        if self.expired():
            self.switch.trip("watchdog")
            return True
        return False

    def start(self, every_s: float = 0.25) -> None:
        def run() -> None:
            while not self._quit.wait(every_s):
                if self.check():
                    return
        self._thread = threading.Thread(target=run, name="desk-watchdog", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._quit.set()
        if self._thread is not None and self._thread is not threading.current_thread():
            self._thread.join(2.0)


def is_stop_word(transcript: str) -> bool:
    """A short utterance that is a stop word (the whole utterance, at most three words: "stop", "fermati subito")."""
    words = (transcript or "").strip().split()
    return 0 < len(words) <= 3 and bool(STOP_WORDS.search(" ".join(words)))


def escape_watcher_supported() -> bool:
    """X11 / XWayland only; native Wayland needs the GNOME shortcut or the portal (DESK-D2)."""
    return bool(os.environ.get("DISPLAY")) and not os.environ.get("WAYLAND_DISPLAY")


async def _beat(session, every_s: float) -> None:
    """The engine's heartbeat: a loop blocked or gone stops beating, and the watchdog stops the desktop."""
    while session.state == "active" and session.watchdog is not None:
        session.watchdog.beat()
        await asyncio.sleep(every_s)


def start_paths(session, section, env: dict | None) -> None:
    """The paths of a new session (session.open_session) that do not wait for the model: the engine watchdog
    (desktop_agent.watchdog_s, 0 = off) and, on X11 / XWayland, the double Escape (desktop_agent.double_escape). Only
    on the real desktop (env None)."""
    watchdog_s = float(getattr(section, "watchdog_s", 0) or 0)
    if watchdog_s > 0:
        session.watchdog = Watchdog(session.switch, watchdog_s)
        session.watchdog.start()
        session.beat_task = asyncio.ensure_future(_beat(session, min(1.0, watchdog_s / 4)))
    if env is None and getattr(section, "double_escape", False) and escape_watcher_supported():
        from engine.tools.desktop.x11 import EscapeWatcher

        watcher = EscapeWatcher(lambda: session.stop("double_escape"))
        if watcher.start():
            session.escape_watcher = watcher
