"""
DESK-03, DESK-GATE and DESK-CONFIRM on a real X server: a PRIVATE Xvfb with its own bus and the GTK 4 fixture app
(scripts/bench/desktop_bench_display.py), started and killed by each test; the owner's screen, keyboard and mouse are
never touched (every action asserts the private display first). Skipped where Xvfb, xdotool or a GTK 4 Python is
missing.

  - a stop during a 2,000-character typing, a drag (a held button), a model wait and a pending confirmation: every
    key and button released, nothing reaches the app after the release
  - the double Escape stops; one Escape does not
  - the X11 identity of a pixel target (title, program, pid) and the focused window
  - with the gate on, a pixel click on Send runs only after the local owner's approval, never when he refuses; a
    click on a window of CarlEgid is never sent
"""

from __future__ import annotations

import asyncio
import os
import shutil
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests.support.script_folders import add_script_folders

add_script_folders("bench")

import desktop_bench_display as display_module  # noqa: E402
from engine.tools.desktop import stop as desktop_stop  # noqa: E402


@pytest.fixture(autouse=True)
def fixture_desktop_tells_takeover(monkeypatch):
    """The fake desktops of these tests declare XInput2 (DESK-04's direct mode): no display is probed."""
    from engine.tools.desktop import modes

    monkeypatch.setattr(modes, "takeover_detectable", lambda env=None, xinput2=None: (True, ""))


pytestmark = pytest.mark.skipif(bool(display_module.missing()), reason="no Xvfb / xdotool / GTK 4 Python here")
WATCH_S = 1.0                                     # longer than the X autorepeat delay (660 ms)


@pytest.fixture
def private():
    owner = (os.environ.get("DISPLAY"), os.environ.get("WAYLAND_DISPLAY"))
    with display_module.PrivateDisplay() as screen:
        app = display_module.FixtureApp(screen, "A").start()
        try:
            yield screen, app
        finally:
            app.stop()
    assert (os.environ.get("DISPLAY"), os.environ.get("WAYLAND_DISPLAY")) == owner
    desktop_stop._SWITCHES.clear()


def _release(screen):
    def release():
        screen.assert_private()
        return desktop_stop.release_inputs_now()
    return release


def _inputs_after(app, moment_ns: int) -> list:
    return [event for event in app.state().get("events", []) if event["t_ns"] > moment_ns
            and event["kind"] in ("editor", "search", "key")]


def _focus(screen, app, widget: str) -> None:
    x, y = app.centre(widget)
    screen.xdotool("mousemove", str(x), str(y), "click", "1")
    time.sleep(0.2)


def test_a_stop_during_a_long_typing_releases_and_nothing_comes_after(private):
    from engine.tools.desktop import control

    screen, app = private
    _focus(screen, app, "editor")
    switch = desktop_stop.StopSwitch("private", release=_release(screen))
    context = SimpleNamespace(services=SimpleNamespace(settings=SimpleNamespace(
        desktop_agent=SimpleNamespace(gate_existing_tools=False))))

    async def scenario():
        screen.assert_private()
        call = switch.track(asyncio.ensure_future(control.KeyboardTypeTool().run({"text": "x" * 2000}, context)))
        await asyncio.sleep(0.6)
        record = await switch.stop("button")
        with pytest.raises(asyncio.CancelledError):
            await call
        return record
    record = asyncio.run(scenario())
    time.sleep(WATCH_S)
    typed = len(app.state()["editor"])
    assert 0 < typed < 2000
    assert app.state()["keys_down"] == []
    assert _inputs_after(app, record.released_ns) == []
    assert record.ack_ms() is not None and record.real_stop_ms() >= record.ack_ms()
    # acknowledged after the X fence: no key the X server stamped later than it (same clock as its key events)
    assert record.x_fence_ms > 0
    assert [event for event in app.state()["events"] if event.get("x_ms", 0) > record.x_fence_ms] == []
    from engine.tools.desktop import x11

    assert x11.held() == ([], [])


def test_a_stop_during_a_drag_releases_the_button(private):
    from engine.tools.desktop import control, x11

    screen, app = private
    x, y = app.centre("list", 0)
    switch = desktop_stop.StopSwitch("private", release=_release(screen))

    async def dragging():
        screen.assert_private()
        await control.run_xdotool("mousemove", str(x), str(y), "mousedown", "1")
        await control.run_xdotool("mousemove", str(x), str(y + 40))
        await asyncio.sleep(30)                                  # the button held: the drag in progress

    async def scenario():
        task = switch.track(asyncio.ensure_future(dragging()))
        await asyncio.sleep(0.4)
        assert x11.held()[1] == [1]                               # the button really is down
        record = await switch.stop("double_escape")
        with pytest.raises(asyncio.CancelledError):
            await task
        return record
    record = asyncio.run(scenario())
    assert record.buttons_released == 1 and x11.held() == ([], [])


def test_a_stop_during_a_model_wait_and_during_a_pending_confirmation(private, tmp_path):
    from engine.tools.desktop import confirm, gate, session as desk
    from engine.tools.desktop import x11

    screen, app = private
    settings = SimpleNamespace(desktop_agent=SimpleNamespace(enabled=True, session_minutes=5, claim_wait_s=0,
                                                               direct_control=True),
                               paths=SimpleNamespace(data_dir=tmp_path))
    env = {"DISPLAY": screen.display}
    sent = []

    def phases(plan_forever: bool):
        async def observe():
            return desk.Observation(1)

        async def plan(_observation):
            if plan_forever:
                await asyncio.sleep(60)                           # the model never answers
            return desk.PlannedStep(gate.DesktopAction("click", gate.Target(role="push button", name="Send",
                                                                             app="fixture")), {"at": "send"})

        async def ask(_card):
            await asyncio.sleep(60)                               # the owner has not answered yet
            return None

        async def identify(_step):
            return confirm.Identity()

        async def execute(_step):
            sent.append(1)
            return desk.Execution(True)

        async def verify(_step, _execution):
            return desk.Verification(True)
        return desk.StepPhases(observe, plan, execute, verify, confirm=ask, identify=identify,
                               release=_release(screen))

    scope = desk.SessionScope(frozenset({"fixture"}), frozenset({"click"}), 5, goal="send the message", mode="direct")
    for plan_forever in (True, False):
        desk.set_chat("live", True)

        async def scenario():
            session = await desk.open_session(settings, desk.Requester(desk.LOCAL_OWNER, "live"), scope, env=env)
            step = asyncio.ensure_future(session.run_step(session.owner, phases(plan_forever)))
            await asyncio.sleep(0.3)
            assert confirm.BROKER.frozen() is (not plan_forever)  # a pending card freezes the input
            assert desk.stop_chat("live")["source"] == "button"
            with pytest.raises(desk.SessionEnded, match="stopped"):
                await step
            return session
        session = asyncio.run(scenario())
        assert session.state == desk.CANCELLED and not confirm.BROKER.frozen()
        assert sent == [] and x11.held() == ([], [])
    desk.stop_all("test end")
    desk._LEASES.clear()


def test_double_escape_stops_and_one_escape_does_not(private):
    from engine.tools.desktop.x11 import EscapeWatcher

    screen, _app = private
    stops = []
    watcher = EscapeWatcher(lambda: stops.append(time.monotonic()))
    assert watcher.start(), watcher.error
    try:
        screen.xdotool("key", "Escape")
        time.sleep(1.3)
        screen.xdotool("key", "a", "b", "c")
        time.sleep(0.3)
        assert stops == []
        screen.xdotool("key", "Escape")
        time.sleep(0.2)
        screen.xdotool("key", "Escape")
        deadline = time.monotonic() + 2
        while not stops and time.monotonic() < deadline:
            time.sleep(0.02)
        assert len(stops) == 1
    finally:
        watcher.stop()
    assert not hasattr(watcher, "keys") and watcher.gesture.last is None    # nothing kept but Escape's last time


def test_the_x11_identity_of_a_pixel_and_of_the_focus(private):
    from engine.tools.desktop import x11

    screen, app = private
    x, y = app.centre("send")
    info = x11.window_at(x, y)
    assert info is not None and info.title == app.title and info.pid == app.process.pid
    assert x11.window_at(1900, 1070) is None                       # the bare root: nothing identified
    _focus(screen, app, "search")
    focused = x11.focused_window()
    assert focused is not None and focused.title == app.title


@pytest.mark.parametrize("approve", [True, False])
def test_with_the_gate_on_a_pixel_click_on_send_waits_for_the_owner(private, approve):
    from engine.core import stream_events
    from engine.tools.desktop import confirm, control

    screen, app = private
    cards = []

    class Owner:
        async def confirm_destructive(self, conversation_id, tool, arguments, summary, preview, emit):
            await emit(stream_events.permission_request("req-live", tool, arguments, summary))
            cards.append(preview["items"][0]["lines"])
            if not approve:
                return "denied"
            assert confirm.route_check("req-live", "confirm_destructive", "user", True, True) == ""
            return "confirmed"

    async def emit(_event):
        return None
    context = SimpleNamespace(conversation_id="live", interactive=True, restricted=False, delegation_depth=0,
                              emit=emit, services=SimpleNamespace(permissions=Owner(), settings=SimpleNamespace(
                                  desktop_agent=SimpleNamespace(gate_existing_tools=True, confirm_seconds=30))))
    x, y = app.centre("send")
    screen.assert_private()
    result = asyncio.run(control.MouseClickTool().run({"x": x, "y": y}, context))
    time.sleep(0.3)
    assert len(cards) == 1 and any(app.title in line for line in cards[0])
    assert result.ok is approve and app.state()["sent"] == (1 if approve else 0)
    assert not confirm.BROKER.frozen()


def test_a_click_on_a_carlegid_window_is_never_sent(private):
    from engine.tools.desktop import control

    screen, _app = private
    other = display_module.FixtureApp(screen, "Z", origin=(900, 0))
    other.__class__ = type("CarlEgidLike", (display_module.FixtureApp,), {"title": property(lambda self: "CarlEgid")})
    other.start()
    try:
        context = SimpleNamespace(conversation_id="live", interactive=True, restricted=False, delegation_depth=0,
                                  services=SimpleNamespace(permissions=None, settings=SimpleNamespace(
                                      desktop_agent=SimpleNamespace(gate_existing_tools=True))))
        x, y = other.centre("send")
        result = asyncio.run(control.MouseClickTool().run({"x": x, "y": y}, context))
        time.sleep(0.3)
        assert not result.ok and "REFUSED" in result.output and other.state()["sent"] == 0
    finally:
        other.stop()
