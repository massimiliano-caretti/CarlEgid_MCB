"""
DESK-06's acceptance on a real X server: a PRIVATE Xvfb with its own bus and the GTK 4 fixture app
(scripts/bench/desktop_bench_display.py), started and killed by each test; the owner's screen is never captured
(every step asserts the private display first). A real desktop session (DESK-02) carries the stream; the deskd
backend uses the session's own carlegid-deskd (built offline from Cargo.lock), the x11 one mss. Skipped where Xvfb,
xdotool or a GTK 4 Python is missing (and the deskd cases without cargo). No nested Wayland compositor is installed
here: the portal backend is checked on fakes only (test_screen_portal.py) and live in DESK-L1.

  - resizing (a resolution change through RandR), unplugging (a RandR monitor removed) and a DPI change never extend
    the capture: every grab is inside the scope, old frames' coordinates are refused, a region is clipped
  - a window that disappears ends its capture; a stop ends the stream; the session's end ends it
  - take_screenshot through the helper (desktop_agent.screenshot_helper) saves the whole screen as a JPEG
"""

from __future__ import annotations

import asyncio
import os
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests.support.script_folders import add_script_folders

add_script_folders("bench")

import desktop_bench_display as display_module  # noqa: E402
from engine.tools.desktop import capture_backends as cb
from engine.tools.desktop import capture_stream as cs  # noqa: E402
from engine.tools.desktop import stop as desktop_stop  # noqa: E402
from engine.tools.desktop.privacy import Box, CaptureRefused, CaptureScope  # noqa: E402

pytestmark = pytest.mark.skipif(bool(display_module.missing()), reason="no Xvfb / xdotool / GTK 4 Python here")
CHAT = "desk06-live"


@pytest.fixture(scope="module")
def helper():
    import desktop_deskd_rig as rig

    binary, _rig, why = rig.build()
    return binary, why


@pytest.fixture
def private(tmp_path):
    owner = (os.environ.get("DISPLAY"), os.environ.get("WAYLAND_DISPLAY"))
    with display_module.PrivateDisplay() as screen:
        app = display_module.FixtureApp(screen, "A").start()
        try:
            yield screen, app, tmp_path
        finally:
            app.stop()
    assert (os.environ.get("DISPLAY"), os.environ.get("WAYLAND_DISPLAY")) == owner
    desktop_stop._SWITCHES.clear()


def xrandr(screen, *args: str) -> None:
    screen.assert_private()
    done = subprocess.run(["xrandr", *args], capture_output=True, text=True, timeout=10)
    assert done.returncode == 0, done.stderr


def settings_for(folder: Path):
    return SimpleNamespace(desktop_agent=SimpleNamespace(
        enabled=True, session_minutes=30, claim_wait_s=0, capture_stream=True, capture_ring=3, capture_fps_active=8,
        capture_fps_idle=1, capture_max_age_s=5, screenshot_helper=True, screenshot_format="jpeg"),
        paths=SimpleNamespace(data_dir=folder / "data"))


async def open_session(folder: Path):
    from engine.tools.desktop import gate
    from engine.tools.desktop import session as desktop_session

    desktop_session.set_chat(CHAT, True)
    return await desktop_session.open_session(
        settings_for(folder), desktop_session.Requester(desktop_session.LOCAL_OWNER, CHAT),
        desktop_session.SessionScope(frozenset({"fixture"}), frozenset(gate.KINDS), 30))


async def backend_for(kind: str, session, helper):
    if kind == "x11":
        return cb.X11Backend()
    binary, why = helper
    if binary is None:
        pytest.skip(why)
    from engine.tools.desktop import deskd_route

    os.environ["CARLEGID_DESKD_BIN"] = str(binary)
    try:
        assert await deskd_route.start_for(session), deskd_route.why_not(session.id)
    finally:
        os.environ.pop("CARLEGID_DESKD_BIN", None)
    return cb.DeskdBackend(deskd_route.handle_for(session.id).client)


def fixture_window(app):
    from engine.tools.desktop import x11_screen

    found = [info for info in x11_screen.top_levels() if info.title == app.title]
    assert len(found) == 1, found
    return found[0]


def inside(box: Box, scope: Box) -> bool:
    return box.x >= scope.x and box.y >= scope.y and box.x + box.width <= scope.x + scope.width \
        and box.y + box.height <= scope.y + scope.height


@pytest.mark.parametrize("kind", ["deskd", "x11"])
def test_a_window_that_disappears_ends_its_capture(private, helper, kind):
    screen, app, folder = private

    async def scenario():
        session = await open_session(folder)
        try:
            backend = await backend_for(kind, session, helper)
            window = fixture_window(app)
            screen.assert_private()
            stream = cs.CaptureStream(session, CaptureScope("window", window=window.window, pid=window.pid), backend,
                                      secrets=lambda box: [])
            frame = await stream.capture_once()
            unchanged = await stream.capture_once()
            app.stop()                                # the window disappears
            await asyncio.sleep(0.3)
            with pytest.raises(CaptureRefused, match="gone"):
                await stream.capture_once()
            return window, frame, unchanged, stream
        finally:
            session.end(reason="test over")
    window, frame, unchanged, stream = asyncio.run(scenario())
    assert frame.box == Box(window.x, window.y, window.width, window.height)
    assert frame.image.size == (window.width, window.height)
    # nothing or only the window changed since (GTK's caret blinks): never a grab outside it
    assert unchanged is None or (unchanged.box == frame.box and inside(unchanged.dirty, frame.box))


@pytest.mark.parametrize("kind", ["deskd", "x11"])
def test_resize_unplug_and_dpi_never_extend_the_capture(private, helper, kind):
    screen, app, folder = private

    async def scenario():
        session = await open_session(folder)
        boxes: list[tuple[str, Box, Box]] = []        # (case, scope at that moment, grabbed box)
        try:
            backend = await backend_for(kind, session, helper)
            # two RandR monitors side by side; the stream follows RIGHT by name
            xrandr(screen, "--setmonitor", "LEFT", "960/254x1080/286+0+0", "none")
            xrandr(screen, "--setmonitor", "RIGHT", "960/254x1080/286+960+0", "none")
            monitor = cs.CaptureStream(session, CaptureScope("monitor", monitor_name="RIGHT"), backend,
                                       secrets=lambda box: [])
            first = await monitor.capture_once()
            boxes.append(("monitor", Box(960, 0, 960, 1080), first.box))
            xrandr(screen, "--dpi", "192")            # a DPI change: X11 coordinates stay pixels
            after_dpi = await monitor.capture_once(force=True)
            if after_dpi is None:
                after_dpi = await monitor.capture_once(force=True)
            boxes.append(("dpi", Box(960, 0, 960, 1080), after_dpi.box))
            xrandr(screen, "--delmonitor", "RIGHT")   # unplugged: never moves to LEFT
            with pytest.raises(CaptureRefused, match="RIGHT is gone"):
                await monitor.capture_once()
            xrandr(screen, "--delmonitor", "LEFT")
            # a region, then the screen shrinks (a new mode) and grows back
            region = cs.CaptureStream(session, CaptureScope("region", region=Box(1000, 500, 600, 400)), backend,
                                      secrets=lambda box: [])
            big = await region.capture_once()
            boxes.append(("region", Box(1000, 500, 600, 400), big.box))
            xrandr(screen, "--newmode", "1280x720", "74.25", "1280", "1390", "1430", "1650", "720", "725", "730",
                   "750")
            xrandr(screen, "--addmode", "screen", "1280x720")
            xrandr(screen, "--output", "screen", "--mode", "1280x720")
            await asyncio.sleep(0.2)
            small = None
            for _ in range(3):                        # a grab the change raced is dropped, then regrabbed
                small = small or await region.capture_once()
            boxes.append(("shrunk", Box(1000, 500, 280, 220), small.box))
            stale = None
            try:
                region.to_screen(big, 5, 5)
            except cs.StaleFrame as exc:
                stale = exc
            xrandr(screen, "--output", "screen", "--mode", "1920x1080")
            await asyncio.sleep(0.2)
            back = None
            for _ in range(3):
                back = back or await region.capture_once()
            boxes.append(("grown back", Box(1000, 500, 600, 400), back.box))
            return boxes, stale, big, small
        finally:
            session.end(reason="test over")
    boxes, stale, big, small = asyncio.run(scenario())
    for case, scope, grabbed in boxes:
        assert inside(grabbed, scope), (case, scope, grabbed)
    assert boxes[0][2] == Box(960, 0, 960, 1080) and boxes[1][2] == Box(960, 0, 960, 1080)
    assert small.box == Box(1000, 500, 280, 220) and small.image.size == (280, 220)
    assert stale is not None                          # the frame from before the resize: its coordinates refused


def test_a_stop_and_the_session_end_end_the_stream(private, helper):
    screen, app, folder = private

    async def scenario():
        session = await open_session(folder)
        backend = await backend_for("deskd", session, helper)
        screen.assert_private()
        stream = cs.CaptureStream(session, CaptureScope("region", region=Box(0, 0, 800, 600)), backend,
                                  secrets=lambda box: [], fps_idle=20).start()
        await asyncio.sleep(0.2)
        frames = stream.stats.frames
        session.stop("button")
        await asyncio.sleep(0.1)
        return stream, frames, session
    stream, frames, session = asyncio.run(scenario())
    assert frames >= 1 and stream.state == cs.ENDED and not stream.ring and session.state != "active"


def test_take_screenshot_through_the_helper_saves_a_jpeg_of_the_whole_screen(private, helper):
    screen, app, folder = private
    from PIL import Image

    from engine.tools.desktop.control import TakeScreenshotTool

    async def scenario():
        session = await open_session(folder)
        try:
            await backend_for("deskd", session, helper)
            seen = []

            async def describe_path(path, question):
                seen.append((Path(path), question))
                return "a fixture window"
            context = SimpleNamespace(workspace=folder, services=SimpleNamespace(
                settings=settings_for(folder), vision=SimpleNamespace(describe_path=describe_path)))
            screen.assert_private()
            result = await TakeScreenshotTool().run({}, context)
            return result, seen
        finally:
            session.end(reason="test over")
    result, seen = asyncio.run(scenario())
    path, question = seen[0]
    assert result.ok and path.suffix == ".jpg" and path.exists() and "1920x1080" in question
    with Image.open(path) as picture:
        assert picture.size == (1920, 1080) and picture.format == "JPEG"
