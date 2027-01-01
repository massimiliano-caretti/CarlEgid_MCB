"""
Continuous capture, bounded (DESK-06): what the desktop agent sees while a desktop session runs. Behind
desktop_agent.capture_stream (off by default); imported only by an open desktop session (session.py), never at
start-up.

  CaptureStream   bound to ONE desktop session (DESK-02) and ONE scope the owner chose (privacy.CaptureScope: a
                  window, a region or a monitor). No session, no capture: every frame checks that the session is
                  alive and not stopped (DESK-03), the session's end ends the stream (its release hook), a takeover
                  of the desktop helper pauses it. Every frame goes through privacy.PrivateCapture (DESK-PRIV): the
                  scope is located again, excluded programs refuse it, secret fields are blacked out, nothing outside
                  the scope is grabbed
  change-gated    a frame is produced only when something changed inside the scope: the helper's DAMAGE (UNCHANGED
                  costs one round trip, nothing is grabbed), PipeWire's own damage-driven frames (portal), or a pixel
                  comparison with the previous grab (the X11 fallback); each frame carries its dirty rectangle
  adaptive rate   fps_active for a few seconds after the session runs a step or poke() (the agent acts, the owner
                  talks), fps_idle otherwise
  bounded         a ring of the last `ring` frames (older ones are dropped, never queued); a frame older than
                  max_age_s, or from an older screen layout, is stale: latest() does not return it and to_screen()
                  refuses its coordinates (StaleFrame)
  stamped         each frame: its observation version (the session's Observation, session.Observation), the
                  monotonic and wall time, the layout generation, the scope's box on the screen and its scale
  layout          per-monitor scale (pixels per screen unit: 1 on X11, the stream's own on a HiDPI portal stream),
                  negative positions (a monitor left of the primary), resolution changes and unplugged monitors: a
                  new layout drops every older frame; a monitor scope follows its monitor BY NAME and ends when it is
                  unplugged; a region is clipped to the screen, never extended; a window scope ends when the window
                  disappears. A capture never grows past the scope

Backends (choose_backend(); capture_backends.py, screen_portal.py):
  deskd     X11 / XWayland: carlegid-deskd's MIT-SHM capture of the scope's rectangle (docs/DESKD.md), the session's
            own helper (deskd_route.py)
  x11       X11 without the helper: mss (XGetImage) of the rectangle, else ImageMagick `import -window root -crop`
  portal    GNOME Wayland: xdg-desktop-portal ScreenCast + PipeWire (screen_portal.py): the portal's own dialog once
            per stream; NOT VERIFIED LIVE (DESK-L1)
  browser   the web interface's screen sharing (getDisplayMedia, camera_mode.js ScreenMode) as the universal
            fallback: frames the interface pushes (feed()); their coordinates are the shared surface's, never the
            desktop's, so they are never used for a click (actionable False)
"""

from __future__ import annotations

import asyncio
import sys
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Callable

from engine.tools.desktop.privacy import Box, CaptureRefused, CaptureScope, Located, PrivateCapture

DESKD, X11, PORTAL, BROWSER = "deskd", "x11", "portal", "browser"
BACKENDS = (DESKD, X11, PORTAL, BROWSER)
RUNNING, PAUSED, ENDED = "running", "paused", "ended"
ACTIVE_S = 3.0                                        # a poke keeps the active rate this long


class StaleFrame(CaptureRefused):
    """A frame's coordinates are not valid any more (a newer layout, dropped from the ring, the stream ended)."""


# --------------------------------------------------------------------------- #
# Layout
# --------------------------------------------------------------------------- #

@dataclass(frozen=True)
class Monitor:
    name: str
    box: Box                                          # screen units; x / y may be negative
    scale: float = 1.0                                # image pixels per screen unit
    dpi: float = 0.0                                  # physical, when the monitor reports its size (0: unknown)
    primary: bool = False


@dataclass(frozen=True)
class Layout:
    generation: int
    screen: Box                                       # the bounding box of every monitor
    monitors: tuple[Monitor, ...] = ()

    def monitor(self, name: str) -> Monitor | None:
        return next((monitor for monitor in self.monitors if monitor.name == name), None)

    def scale_at(self, box: Box) -> float:
        """The scale of the monitor holding most of the box (1 when none does)."""
        best, area = 1.0, 0
        for monitor in self.monitors:
            inside = monitor.box.intersect(box)
            if inside is not None and inside.width * inside.height > area:
                best, area = monitor.scale, inside.width * inside.height
        return best


class Generations:
    """A layout generation that changes whenever its key does (the screen's size, the monitors, their scales)."""

    def __init__(self):
        self.key, self.value = None, 0

    def of(self, key) -> int:
        if key != self.key:
            self.key, self.value = key, self.value + 1
        return self.value

    def bump(self) -> None:
        """Something the key does not show changed (the helper saw the screen change): the next layout is new."""
        self.key = object()


# --------------------------------------------------------------------------- #
# Backends
# --------------------------------------------------------------------------- #

STALE_GEN = -1                                        # Grab.layout_gen of a grab the screen changed under


@dataclass
class Grab:
    image: object                                     # PIL RGB picture of exactly `box` (scaled by `scale`); None: stale
    box: Box
    scale: float
    layout_gen: int
    dirty: Box | None = None                          # what changed since the previous grab of this box (screen units)
    grab_ms: float = 0.0


class Backend:
    name = ""
    actionable = True                                 # its coordinates are the desktop's (a click may use them)

    async def layout(self) -> Layout:
        raise NotImplementedError

    async def grab(self, box: Box, force: bool, layout: Layout) -> Grab | None:
        """The picture of `box` (wholly on the screen), None when nothing changed in it since its last grab, or a
        Grab with layout_gen STALE_GEN when the screen changed under it (the stream locates the scope again)."""
        raise NotImplementedError

    async def _stale_or_raise(self, layout: Layout, box: Box, why: str) -> Grab:
        """A grab that failed: the screen changed since `layout` (stale, located again) or a real refusal."""
        fresh = await self.layout()
        if fresh.generation != layout.generation:
            return Grab(None, box, 1.0, STALE_GEN)
        raise CaptureRefused(why)

    def locate_window(self, scope: CaptureScope) -> Located | None:
        raise CaptureRefused(f"the {self.name} capture cannot follow a window: choose a region or a monitor")

    def paused(self) -> bool:
        return False

    async def close(self) -> None:
        return None


# --------------------------------------------------------------------------- #
# The stream
# --------------------------------------------------------------------------- #

@dataclass(frozen=True, eq=False)                     # compared by identity (a frame is one grab)
class StreamFrame:
    version: int                                      # the observation version (session.Observation)
    image: object                                     # PIL RGB picture of the scope only, secret fields black
    box: Box                                          # where it is on the screen (screen units)
    scale: float                                      # image pixels per screen unit
    layout_gen: int
    mono_ns: int
    wall_s: float
    masked: int = 0
    dirty: Box | None = None
    backend: str = ""
    actionable: bool = True
    grab_ms: float = 0.0


@dataclass
class StreamStats:
    frames: int = 0
    unchanged: int = 0
    dropped_stale: int = 0                            # frames dropped because the layout changed
    layouts: int = 0
    paused: int = 0
    grab_ms: list[float] = field(default_factory=list)


class CaptureStream:
    def __init__(self, session, scope: CaptureScope, backend: Backend, *, secrets: Callable[[Box], list[Box]],
                 ring: int = 3, fps_active: float = 8.0, fps_idle: float = 1.0, max_age_s: float = 2.0,
                 excluded_apps: tuple[str, ...] = (), clock: Callable[[], float] = time.monotonic):
        if scope.kind not in ("window", "region", "monitor"):
            raise CaptureRefused(f"unknown capture scope {scope.kind!r}: window, region or monitor")
        self.session, self.scope, self.backend = session, scope, backend
        self.ring: deque[StreamFrame] = deque(maxlen=max(1, int(ring)))
        self.fps_active, self.fps_idle = max(0.1, float(fps_active)), max(0.05, float(fps_idle))
        self.max_age_s = float(max_age_s)
        self.clock = clock
        self.state, self.end_reason = RUNNING, ""
        self.stats = StreamStats()
        self.layout: Layout | None = None
        self._active_until = 0.0
        self._wake: asyncio.Event | None = None
        self._task: asyncio.Task | None = None
        self._force = True
        self._monitor_name = scope.monitor_name
        self._steps_seen = getattr(session, "steps", None)
        self.private = PrivateCapture(scope, alive=self._session_alive, locate=self._locate, grab=self._no_sync_grab,
                                      secrets=secrets, excluded_apps=excluded_apps)

    # ---- the session
    def _session_alive(self) -> bool:
        switch = getattr(self.session, "switch", None)
        return self.session.alive() and getattr(switch, "tripped", None) is None

    def _check(self) -> None:
        if self.state == ENDED:
            raise CaptureRefused(f"the capture ended: {self.end_reason}")
        if not self._session_alive():
            self.end("the desktop session ended or was stopped")
            raise CaptureRefused("no authorised desktop session: the capture ended")

    @staticmethod
    def _no_sync_grab(_box):
        raise RuntimeError("the stream grabs through its backend")

    def _locate(self, scope: CaptureScope) -> Located | None:
        if scope.kind == "monitor":
            layout = self.layout
            if not self._monitor_name and layout is not None and scope.monitor is not None \
                    and 0 <= scope.monitor < len(layout.monitors):
                self._monitor_name = layout.monitors[scope.monitor].name      # followed by name from now on
            monitor = layout.monitor(self._monitor_name) if layout is not None else None
            if monitor is None:
                raise CaptureRefused(f"the monitor {self._monitor_name or scope.monitor} is gone (unplugged or "
                                     "turned off): the capture ends, it never moves to another monitor")
            return Located(monitor.box, title=monitor.name)
        return self.backend.locate_window(scope)

    # ---- rate
    def poke(self, why: str = "acting", seconds: float = ACTIVE_S) -> None:
        """The agent acts or the owner talks: the active rate for `seconds`, and a frame now."""
        self._active_until = max(self._active_until, self.clock() + seconds)
        if self._wake is not None:
            self._wake.set()

    def interval(self) -> float:
        steps = getattr(self.session, "steps", None)
        if steps != self._steps_seen:                 # the session ran a step since (DESK-02): the agent acts
            self._steps_seen = steps
            self._active_until = max(self._active_until, self.clock() + ACTIVE_S)
        return 1.0 / (self.fps_active if self.clock() < self._active_until else self.fps_idle)

    # ---- frames
    async def capture_once(self, force: bool = False) -> StreamFrame | None:
        """One step: a new frame, or None (nothing changed, paused, or a layout change made the grab stale)."""
        self._check()
        if self.backend.paused():                     # the owner took the desktop back: nothing is looked at
            self.state = PAUSED
            self.stats.paused += 1
            return None
        self.state = RUNNING
        layout = await self.backend.layout()
        if self.layout is None or layout.generation != self.layout.generation:
            if self.layout is not None:
                self.stats.layouts += 1
                self.stats.dropped_stale += len(self.ring)
            self.ring.clear()                         # coordinates of an older layout are never returned
            self.layout, force = layout, True
        self.private.screen = layout.screen
        box, rects = await asyncio.to_thread(self.private.prepare)
        ink = sys.modules.get("engine.tools.desktop.overlay")      # DESK-05: the frame never holds the ink
        grabbing = self.backend.grab(box, force or self._force, layout)
        grab = await (ink.fenced(grabbing) if ink is not None else grabbing)
        if grab is None:
            self.stats.unchanged += 1
            return None
        if grab.layout_gen != layout.generation:      # the screen changed during the grab: dropped, regrabbed
            self.layout, self._force = None, True
            self.stats.dropped_stale += 1
            return None
        self._check()                                 # stopped during the grab: the frame is dropped
        self._force = False
        frame = self.private.finish(grab.image, grab.box, rects, grab.scale)
        stream_frame = StreamFrame(frame.version, frame.image, frame.box, grab.scale, layout.generation,
                                   time.monotonic_ns(), time.time(), frame.masked, grab.dirty, self.backend.name,
                                   self.backend.actionable, round(grab.grab_ms, 3))
        self.ring.append(stream_frame)
        self.stats.frames += 1
        self.stats.grab_ms = (self.stats.grab_ms + [stream_frame.grab_ms])[-256:]
        return stream_frame

    def latest(self, max_age_s: float | None = None) -> StreamFrame | None:
        """The newest frame still valid: same layout, younger than max_age_s (stale frames are dropped here)."""
        limit = self.max_age_s if max_age_s is None else max_age_s
        now = time.monotonic_ns()
        while self.ring and (now - self.ring[0].mono_ns) / 1e9 > limit:
            self.ring.popleft()
        if not self.ring or self.layout is None or self.ring[-1].layout_gen != self.layout.generation:
            return None
        return self.ring[-1]

    def observation(self, max_age_s: float | None = None):
        """The latest frame as the session's Observation (version = the frame's), or None."""
        from engine.tools.desktop.session import Observation

        frame = self.latest(max_age_s)
        return None if frame is None else Observation(version=frame.version, data=frame)

    def to_screen(self, frame: StreamFrame, x: float, y: float) -> tuple[int, int]:
        """A point of the frame's picture as screen coordinates; StaleFrame when the frame's layout is not current,
        it left the ring, or the stream ended (never stale coordinates)."""
        if not frame.actionable:
            raise StaleFrame("a shared browser surface is not the desktop: its coordinates are never clicked")
        if self.state == ENDED or self.layout is None or frame.layout_gen != self.layout.generation \
                or not any(kept is frame for kept in self.ring):
            raise StaleFrame("the frame is stale (the screen changed or a newer frame replaced it): observe again")
        if not (0 <= x < frame.image.size[0] and 0 <= y < frame.image.size[1]):
            raise StaleFrame("the point is outside the frame")
        return int(frame.box.x + x / frame.scale), int(frame.box.y + y / frame.scale)

    # ---- running
    async def run(self) -> None:
        self._wake = asyncio.Event()
        while self.state != ENDED:
            try:
                await self.capture_once()
            except CaptureRefused as exc:
                self.end(str(exc))
                break
            except Exception as exc:                  # a backend that broke: the capture ends, said
                self.end(f"the capture failed: {type(exc).__name__}: {exc}"[:300])
                break
            self._wake.clear()
            try:
                await asyncio.wait_for(self._wake.wait(), timeout=self.interval())
            except asyncio.TimeoutError:
                pass

    def start(self) -> "CaptureStream":
        self._task = asyncio.ensure_future(self.run())
        self.session.release_hooks.append(self._on_session_end)
        self.session.capture_stream = self
        _capturing(True)
        return self

    def _on_session_end(self) -> None:
        self.end("the desktop session ended")

    def end(self, reason: str) -> None:
        if self.state == ENDED:
            return
        self.state, self.end_reason = ENDED, reason
        _capturing(False)
        self.ring.clear()
        self.private.revoke()
        closing = getattr(self.private.secrets, "close", None)
        if closing is not None:
            closing()                                 # the accessibility reader it may have started
        if self._wake is not None:
            self._wake.set()
        if getattr(self.session, "capture_stream", None) is self:
            self.session.capture_stream = None
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = None
        if loop is not None:
            loop.create_task(self.backend.close())

    async def aclose(self, reason: str = "closed") -> None:
        self.end(reason)
        if self._task is not None:
            await asyncio.gather(self._task, return_exceptions=True)
        await self.backend.close()

    def describe(self) -> dict:
        frame = self.ring[-1] if self.ring else None
        return {"state": self.state, "end_reason": self.end_reason, "backend": self.backend.name,
                "scope": self.scope.kind, "frames": self.stats.frames, "unchanged": self.stats.unchanged,
                "dropped_stale": self.stats.dropped_stale, "ring": len(self.ring), "ring_max": self.ring.maxlen,
                "rate_fps": round(1.0 / self.interval(), 2), "version": frame.version if frame else 0}


# --------------------------------------------------------------------------- #
# Opening a stream for a session
# --------------------------------------------------------------------------- #

def _capturing(on: bool) -> None:
    ink = sys.modules.get("engine.tools.desktop.overlay")          # DESK-05: "capturing" always in view
    if ink is not None:
        ink.set_capturing(on)


def choose_backend(preference: str = "auto", env: dict | None = None) -> str:
    """The backend for this desktop: X11 / XWayland windows -> deskd (or x11 without the helper); a native GNOME
    Wayland session -> portal; elsewhere the browser's screen sharing."""
    import os

    env = os.environ if env is None else env
    if preference in BACKENDS:
        return preference
    wayland = bool(env.get("WAYLAND_DISPLAY")) or env.get("XDG_SESSION_TYPE") == "wayland"
    if wayland and "gnome" in env.get("XDG_CURRENT_DESKTOP", "").lower():
        return PORTAL
    if env.get("DISPLAY") and not wayland:
        return DESKD
    if env.get("DISPLAY"):
        return DESKD                                  # XWayland windows only (docs/DESKD.md)
    return BROWSER


async def open_stream(settings, session, scope: CaptureScope, *, backend: Backend | None = None,
                      secrets: Callable[[Box], list[Box]] | None = None, start: bool = True) -> CaptureStream:
    """The capture stream of a running desktop session (desktop_agent.capture_stream on), started; CaptureRefused
    otherwise. The deskd backend uses the session's own helper, started for it when needed (deskd_route.start_for);
    without the helper, the x11 backend."""
    section = getattr(settings, "desktop_agent", None)
    if not getattr(section, "enabled", False) or not getattr(section, "capture_stream", False):
        raise CaptureRefused("continuous capture is off (desktop_agent.capture_stream)")
    if not session.alive():
        raise CaptureRefused("no authorised desktop session")
    from engine.tools.desktop.capture_backends import AccessibleSecrets, BrowserBackend, DeskdBackend, X11Backend

    if backend is None:
        kind = choose_backend(str(getattr(section, "capture_backend", "auto") or "auto"))
        if kind == DESKD:
            from engine.tools.desktop import deskd_route

            handle = deskd_route.handle_for(session.id) if await deskd_route.start_for(session) else None
            backend = DeskdBackend(handle.client) if handle is not None else X11Backend()
        elif kind == X11:
            backend = X11Backend()
        elif kind == PORTAL:
            from engine.tools.desktop.screen_portal import PortalBackend, fallback_backend, portal_tools

            missing = portal_tools()                  # no dbus_fast / GStreamer: the browser's sharing instead
            backend = fallback_backend(missing) if missing else PortalBackend(scope)
        else:
            backend = BrowserBackend()
    stream = CaptureStream(session, scope, backend, secrets=secrets if secrets is not None else AccessibleSecrets(),
                           ring=int(getattr(section, "capture_ring", 3) or 3),
                           fps_active=float(getattr(section, "capture_fps_active", 8.0) or 8.0),
                           fps_idle=float(getattr(section, "capture_fps_idle", 1.0) or 1.0),
                           max_age_s=float(getattr(section, "capture_max_age_s", 2.0) or 2.0))
    return stream.start() if start else stream
