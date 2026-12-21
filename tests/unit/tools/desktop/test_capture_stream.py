"""
DESK-06, the continuous capture (engine/tools/desktop/capture_stream.py), offline on a scripted backend: no screen is
captured here (the live acceptance runs in a private Xvfb: test_capture_stream_live.py).

  - no session, no capture; a stop or the session's end ends the stream; a takeover pauses it
  - change-gated (an unchanged scope gives no frame), bounded (a ring of N), stamped (versions, times, layout)
  - the secret fields are black in every frame; an excluded program or an unplaceable secret gives no frame
  - a new layout drops every older frame and refuses its coordinates; a monitor followed by name ends when it is
    unplugged (never moves to another); a region is clipped, never extended; a vanished window ends the capture
  - the rate: active after a poke, idle otherwise; a HiDPI scale maps pixels back to screen units
  - off by default; take_screenshot keeps today's path when the helper path does not apply
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from engine.tools.desktop import capture_backends as cb
from engine.tools.desktop import capture_stream as cs
from engine.tools.desktop.privacy import Box, CaptureRefused, CaptureScope, Located, SecretUnplaced


class FakeSession:
    def __init__(self):
        self.id = "s1"
        self.state = "active"
        self.switch = SimpleNamespace(tripped=None)
        self.release_hooks = []
        self.capture_stream = None

    def alive(self):
        return self.state == "active"

    def end(self):
        self.state = "ended"
        for hook in list(self.release_hooks):
            hook()


class ScriptedBackend(cs.Backend):
    """A screen the test changes by hand: monitors, a window, pixels per box."""

    name = "scripted"

    def __init__(self, screen=(1920, 1080), monitors=None, scale=1.0):
        self.generations = cs.Generations()
        self.screen = screen
        self.monitors = monitors or [("A", Box(0, 0, 1920, 1080))]
        self.scale = scale
        self.window = Located(Box(100, 50, 400, 300), app="editor", title="Notes")
        self.content = 0                              # bumped = "something changed"
        self.seen: dict = {}
        self.grabs: list[Box] = []
        self.is_paused = False
        self.stale_next = False

    async def layout(self):
        monitors = tuple(cs.Monitor(name, box, self.scale) for name, box in self.monitors)
        key = (self.screen, monitors)
        left = min([0] + [monitor.box.x for monitor in monitors])
        top = min([0] + [monitor.box.y for monitor in monitors])
        right = max([self.screen[0]] + [monitor.box.x + monitor.box.width for monitor in monitors])
        bottom = max([self.screen[1]] + [monitor.box.y + monitor.box.height for monitor in monitors])
        return cs.Layout(self.generations.of(key), Box(left, top, right - left, bottom - top), monitors)

    def locate_window(self, scope):
        return self.window

    def paused(self):
        return self.is_paused

    async def grab(self, box, force, layout):
        from PIL import Image

        if self.stale_next:
            self.stale_next = False
            return cs.Grab(None, box, 1.0, cs.STALE_GEN)
        if not force and self.seen.get(box) == self.content:
            return None
        self.seen[box] = self.content
        self.grabs.append(box)
        size = (round(box.width * self.scale), round(box.height * self.scale))
        return cs.Grab(Image.new("RGB", size, (255, 255, 255)), box, self.scale, layout.generation, box)


def stream_for(scope, backend=None, secrets=lambda box: [], **options):
    session = FakeSession()
    backend = backend or ScriptedBackend()
    return session, backend, cs.CaptureStream(session, scope, backend, secrets=secrets, **options)


def run(coro):
    return asyncio.run(coro)


WINDOW = CaptureScope("window", window=7, title="Notes")


def test_frames_only_while_the_session_lives_and_the_end_ends_the_stream():
    async def scenario():
        session, backend, stream = stream_for(WINDOW)
        stream.start()
        await asyncio.sleep(0.05)
        first = stream.latest()
        session.end()                                 # its release hook ends the stream
        await asyncio.sleep(0.01)
        return stream, first, session
    stream, first, session = run(scenario())
    assert first is not None and first.version == 1 and first.box == Box(100, 50, 400, 300)
    assert stream.state == cs.ENDED and not stream.ring and session.capture_stream is None
    with pytest.raises(CaptureRefused):
        run(stream.capture_once())


def test_a_stop_ends_and_a_takeover_pauses():
    async def scenario():
        session, backend, stream = stream_for(WINDOW)
        assert await stream.capture_once(force=True) is not None
        backend.is_paused = True
        paused = await stream.capture_once(force=True)
        state = stream.state
        backend.is_paused = False
        session.switch.tripped = SimpleNamespace(source="button")
        with pytest.raises(CaptureRefused):
            await stream.capture_once(force=True)
        return paused, state, stream
    paused, state, stream = run(scenario())
    assert paused is None and state == cs.PAUSED and stream.state == cs.ENDED and "stopped" in stream.end_reason


def test_change_gated_bounded_and_stamped():
    async def scenario():
        _session, backend, stream = stream_for(WINDOW, ring=3)
        frames = [await stream.capture_once()]
        frames.append(await stream.capture_once())     # nothing changed: no frame
        for _ in range(4):
            backend.content += 1
            frames.append(await stream.capture_once())
        return backend, stream, frames
    backend, stream, frames = run(scenario())
    assert frames[1] is None and stream.stats.unchanged == 1
    made = [frame for frame in frames if frame is not None]
    assert [frame.version for frame in made] == [1, 2, 3, 4, 5]
    assert len(stream.ring) == 3 and [frame.version for frame in stream.ring] == [3, 4, 5]
    assert all(later.mono_ns >= earlier.mono_ns for earlier, later in zip(made, made[1:]))
    assert stream.observation().version == 5 and stream.observation().data is made[-1]
    assert all(box == Box(100, 50, 400, 300) for box in backend.grabs)     # never more than the scope


def test_secret_fields_are_black_in_every_frame_and_an_unplaceable_one_gives_none():
    secret = Box(150, 100, 80, 20)
    calls = []

    def secrets(box):
        calls.append(box)
        return [secret]

    async def scenario():
        _session, backend, stream = stream_for(WINDOW, secrets=secrets)
        frames = []
        for _ in range(3):
            backend.content += 1
            frames.append(await stream.capture_once())
        return frames
    frames = run(scenario())
    assert len(calls) == 3
    for frame in frames:
        assert frame.masked == 1
        assert frame.image.getpixel((50, 50)) == (0, 0, 0) and frame.image.getpixel((129, 69)) == (0, 0, 0)
        assert frame.image.getpixel((49, 49)) == (255, 255, 255) and frame.image.getpixel((130, 70)) == (255, 255, 255)

    def unplaced(box):
        raise SecretUnplaced("password text has no position")
    _s, _b, stream = stream_for(WINDOW, secrets=unplaced)
    with pytest.raises(CaptureRefused, match="cannot be masked"):
        run(stream.capture_once())


def test_hidpi_masks_scale_and_points_map_back():
    async def scenario():
        _session, backend, stream = stream_for(WINDOW, backend=ScriptedBackend(scale=2.0),
                                               secrets=lambda box: [Box(150, 100, 10, 10)])
        return stream, await stream.capture_once()
    stream, frame = run(scenario())
    assert frame.image.size == (800, 600) and frame.scale == 2.0
    assert frame.image.getpixel((100, 100)) == (0, 0, 0) and frame.image.getpixel((119, 119)) == (0, 0, 0)
    assert frame.image.getpixel((120, 120)) == (255, 255, 255)
    assert stream.to_screen(frame, 200, 100) == (200, 100)          # 100 + 200/2, 50 + 100/2


def test_an_excluded_program_or_a_covering_one_gives_no_frame():
    backend = ScriptedBackend()
    backend.window = Located(Box(100, 50, 400, 300), app="keepassxc", title="Vault")
    _s, _b, stream = stream_for(WINDOW, backend=backend)
    with pytest.raises(CaptureRefused, match="never captured"):
        run(stream.capture_once())
    backend = ScriptedBackend()
    backend.window = Located(Box(100, 50, 400, 300), app="editor", covered_by=("Bitwarden",))
    _s, _b, stream = stream_for(WINDOW, backend=backend)
    with pytest.raises(CaptureRefused, match="private program"):
        run(stream.capture_once())


def test_a_vanished_window_ends_its_capture_in_the_running_loop():
    async def scenario():
        _session, backend, stream = stream_for(WINDOW, fps_idle=50)
        stream.start()
        await asyncio.sleep(0.05)
        backend.window = None
        await asyncio.sleep(0.1)
        return stream
    stream = run(scenario())
    assert stream.state == cs.ENDED and "gone" in stream.end_reason and not stream.ring


def test_a_new_layout_drops_older_frames_and_refuses_their_coordinates():
    async def scenario():
        _session, backend, stream = stream_for(CaptureScope("region", region=Box(1500, 800, 600, 400)))
        old = await stream.capture_once()
        point = stream.to_screen(old, 10, 10)
        backend.screen = (1920, 1200)                 # a resolution change
        backend.monitors = [("A", Box(0, 0, 1920, 1200))]
        new = await stream.capture_once()
        return stream, old, point, new
    stream, old, point, new = run(scenario())
    assert old.box == Box(1500, 800, 420, 280) and point == (1510, 810)       # clipped to the screen
    assert new.box == Box(1500, 800, 420, 400) and list(stream.ring) == [new]
    with pytest.raises(cs.StaleFrame):
        stream.to_screen(old, 10, 10)
    assert stream.to_screen(new, 10, 10) == (1510, 810)
    assert stream.stats.dropped_stale == 1 and stream.stats.layouts == 1


def test_a_region_shrinks_with_the_screen_and_ends_when_off_it():
    async def scenario():
        _session, backend, stream = stream_for(CaptureScope("region", region=Box(1000, 600, 600, 400)))
        first = await stream.capture_once()
        backend.screen = (1280, 720)
        backend.monitors = [("A", Box(0, 0, 1280, 720))]
        second = await stream.capture_once()
        backend.screen = (800, 600)
        backend.monitors = [("A", Box(0, 0, 800, 600))]
        with pytest.raises(CaptureRefused, match="off the screen"):
            await stream.capture_once()
        return first, second
    first, second = run(scenario())
    assert first.box == Box(1000, 600, 600, 400)
    assert second.box == Box(1000, 600, 280, 120)                 # never extended past the region or the screen


def test_a_monitor_is_followed_by_name_and_its_unplug_ends_the_capture():
    left, right = Box(-1280, 0, 1280, 1024), Box(0, 0, 1920, 1080)

    async def scenario():
        backend = ScriptedBackend(monitors=[("DP-1", left), ("HDMI-1", right)])
        _session, backend, stream = stream_for(CaptureScope("monitor", monitor=0), backend=backend)
        first = await stream.capture_once()
        backend.monitors = [("HDMI-1", right)]          # DP-1 unplugged: index 0 is now another monitor
        with pytest.raises(CaptureRefused, match="DP-1 is gone"):
            await stream.capture_once()
        return first, backend
    first, backend = run(scenario())
    assert first.box == left and backend.grabs == [left]          # negative coordinates kept, never HDMI-1
    point = (first.box.x + 5, first.box.y + 5)
    assert point == (-1275, 5)


def test_a_grab_the_screen_changed_under_is_dropped_and_regrabbed():
    async def scenario():
        _session, backend, stream = stream_for(WINDOW)
        await stream.capture_once()
        backend.stale_next = True
        backend.content += 1
        dropped = await stream.capture_once()
        again = await stream.capture_once()
        return dropped, again, stream
    dropped, again, stream = run(scenario())
    assert dropped is None and again is not None and stream.stats.dropped_stale == 1


def test_latest_drops_stale_frames_by_age():
    async def scenario():
        _session, _backend, stream = stream_for(WINDOW, max_age_s=0.05)
        await stream.capture_once()
        fresh = stream.latest()
        await asyncio.sleep(0.08)
        return fresh, stream.latest(), stream
    fresh, aged, stream = run(scenario())
    assert fresh is not None and aged is None and not stream.ring


def test_the_rate_is_active_after_a_poke_and_idle_otherwise():
    now = [100.0]
    _session, _backend, stream = stream_for(WINDOW, fps_active=10, fps_idle=0.5, clock=lambda: now[0])
    assert stream.interval() == 2.0
    stream.poke("acting", seconds=3)
    assert stream.interval() == 0.1
    now[0] += 3.5
    assert stream.interval() == 2.0


def test_browser_frames_are_never_actionable():
    from PIL import Image

    async def scenario():
        backend = cb.BrowserBackend()
        _session, backend, stream = stream_for(CaptureScope("monitor", monitor=0), backend=backend)
        with pytest.raises(CaptureRefused, match="no shared screen"):
            await stream.capture_once()
        _session, _b, stream = stream_for(CaptureScope("monitor", monitor=0), backend=backend)
        backend.feed(Image.new("RGB", (640, 360), (9, 9, 9)))
        frame = await stream.capture_once()
        none = await stream.capture_once()
        return stream, frame, none
    stream, frame, none = run(scenario())
    assert frame.box == Box(0, 0, 640, 360) and none is None and not frame.actionable
    with pytest.raises(cs.StaleFrame, match="never clicked"):
        stream.to_screen(frame, 1, 1)


def test_open_stream_is_off_by_default_and_needs_a_live_session():
    off = SimpleNamespace(desktop_agent=SimpleNamespace(enabled=True, capture_stream=False))
    session = FakeSession()
    with pytest.raises(CaptureRefused, match="off"):
        run(cs.open_stream(off, session, WINDOW, backend=ScriptedBackend()))
    on = SimpleNamespace(desktop_agent=SimpleNamespace(enabled=True, capture_stream=True, capture_ring=2,
                                                       capture_fps_active=4, capture_fps_idle=1, capture_max_age_s=2))
    session.state = "ended"
    with pytest.raises(CaptureRefused, match="no authorised"):
        run(cs.open_stream(on, session, WINDOW, backend=ScriptedBackend()))

    async def started():
        live = FakeSession()
        stream = await cs.open_stream(on, live, WINDOW, backend=ScriptedBackend(), secrets=lambda box: [])
        await asyncio.sleep(0.02)
        await stream.aclose()
        return stream, live
    stream, live = run(started())
    assert stream.ring.maxlen == 2 and stream.stats.frames >= 1 and live.capture_stream is None


def test_choose_backend():
    assert cs.choose_backend("auto", {"DISPLAY": ":1"}) == cs.DESKD
    assert cs.choose_backend("auto", {"WAYLAND_DISPLAY": "wayland-0", "XDG_CURRENT_DESKTOP": "ubuntu:GNOME",
                                      "DISPLAY": ":0"}) == cs.PORTAL
    assert cs.choose_backend("auto", {}) == cs.BROWSER
    assert cs.choose_backend("x11", {"WAYLAND_DISPLAY": "w"}) == cs.X11


def test_accessible_secrets_place_fields_with_the_x11_origin(monkeypatch):
    from engine.tools.desktop import x11, x11_screen

    class Reader:
        def where(self):
            return "fake"

        def call(self, request):
            if request["op"] == "windows":
                return {"windows": [{"title": "Login", "pid": 5, "path": [0, 0], "showing": True},
                                    {"title": "Far", "pid": 6, "path": [1, 0], "showing": True}]}
            if request["title"] == "Far":
                raise AssertionError("a window outside the box is never read")
            return {"nodes": [{"role": "password text", "name": "Password", "bounds": [10, 20, 100, 24]},
                              {"role": "push button", "name": "OK", "bounds": [10, 60, 50, 24]}]}
    monkeypatch.setattr(x11_screen, "top_levels", lambda: [x11.WindowInfo(1, "Login", "app", 5, 300, 200, 400, 300),
                                                    x11.WindowInfo(2, "Far", "app", 6, 3000, 3000, 10, 10)])
    rects = cb.AccessibleSecrets(Reader())(Box(0, 0, 1920, 1080))
    assert rects == [Box(310, 220, 100, 24)]

    class Unplaced(Reader):
        def call(self, request):
            if request["op"] == "dump":
                return {"nodes": [{"role": "password text", "name": "PIN", "bounds": None}]}
            return super().call(request)
    with pytest.raises(SecretUnplaced):
        cb.AccessibleSecrets(Unplaced())(Box(0, 0, 1920, 1080))


def test_take_screenshot_keeps_todays_path_when_the_helper_path_does_not_apply(tmp_path):
    from engine.tools.desktop import deskd_screenshot

    off = SimpleNamespace(services=SimpleNamespace(settings=SimpleNamespace(
        desktop_agent=SimpleNamespace(enabled=True, screenshot_helper=False))), workspace=tmp_path)
    assert run(deskd_screenshot.capture(off)) is None
