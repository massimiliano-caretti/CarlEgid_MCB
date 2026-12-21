"""
The chat's Desktop mode on a real X server, through the tool entry points the chat model calls (control.py's
take_screenshot / mouse_click / keyboard_type / keyboard_key run()): a PRIVATE Xvfb with its own session bus AND its own
accessibility bus (scripts/bench/desktop_bench_display.py, a11y=True) and the GTK 4 fixture app of DESK-00, started and
killed by each test; the owner's screen, keyboard, mouse and accessibility bus are never touched. Skipped where Xvfb,
xdotool, a GTK 4 Python or at-spi2-registryd is missing.

  - guide and simulation: a click, a typing and a key come back as words; the fixture sees no event at all
  - background: Send pressed through its own accessible action (after the owner's card), text inserted into the
    focused editor through its text interface; the pointer does not move, the focus does not change; keys refused
  - direct: typing and ctrl+s through xdotool reach the editor and save it
  - take_screenshot: a real frame of the private display, its analysis fenced as untrusted screen data
"""

from __future__ import annotations

import asyncio
import os
import time

import pytest

from tests.support.script_folders import add_script_folders

add_script_folders("bench")

import desktop_bench_display as display_module  # noqa: E402
from engine.tools.desktop import chat_mode  # noqa: E402
from engine.tools.desktop import session as desk  # noqa: E402
from tests.unit.tools.desktop.test_chat_desktop import CHAT, Permissions, make_context, make_settings, tools  # noqa: E402

pytestmark = pytest.mark.skipif(bool(display_module.missing()) or bool(display_module.a11y_missing()),
                                reason="no Xvfb / xdotool / GTK 4 Python / at-spi2-registryd here")


@pytest.fixture
def live(monkeypatch, tmp_path):
    from engine.tools.desktop import chat_desktop, targets, x11

    owner = (os.environ.get("DISPLAY"), os.environ.get("WAYLAND_DISPLAY"), os.environ.get("AT_SPI_BUS_ADDRESS"))
    with display_module.PrivateDisplay(a11y=True) as screen:
        app = display_module.FixtureApp(screen, "A").start()
        resolver = targets.Resolver()
        monkeypatch.setattr(targets, "shared", lambda: resolver)
        monkeypatch.setattr(chat_desktop, "ENV", None)            # the session claims the private display
        settings = make_settings(tmp_path)
        try:
            yield screen, app, resolver, settings, x11
        finally:
            desk.stop_all("test end")
            desk._LEASES.clear()
            chat_mode.forget_all()
            chat_desktop.forget(CHAT)
            resolver.reader.close()
            app.stop()
    assert (os.environ.get("DISPLAY"), os.environ.get("WAYLAND_DISPLAY"),
            os.environ.get("AT_SPI_BUS_ADDRESS")) == owner
    assert not screen.folder.exists()


def _settle(app, field: str, expected, timeout: float = 3.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if app.state().get(field) == expected:
            return True
        time.sleep(0.02)
    return app.state().get(field) == expected


def _events_since(app, since: int) -> list:
    return [event for event in app.state().get("events", []) if event["t_ns"] >= since]


@pytest.mark.parametrize("mode", ["guide", "simulation"])
def test_guide_and_simulation_send_nothing_from_the_chat(live, mode):
    screen, app, _resolver, settings, x11 = live
    desk.set_chat(CHAT, True)
    chat_mode.set_mode(CHAT, mode, settings.desktop_agent)
    context = make_context(settings)
    kit = tools()
    since = time.monotonic_ns()
    pointer = x11.pointer()
    clicked = asyncio.run(kit.click.run(dict(zip(("x", "y"), app.centre("send"))), context))
    typed = asyncio.run(kit.type.run({"text": "fattura"}, context))
    pressed = asyncio.run(kit.key.run({"keys": "ctrl+s"}, context))
    word = "GUIDE MODE" if mode == "guide" else "SIMULATION"
    assert all(result.ok and word in result.output for result in (clicked, typed, pressed)), clicked.output
    assert "\"Send\"" in clicked.output                         # the fixture's own button, named through AT-SPI
    time.sleep(0.3)
    assert _events_since(app, since) == [] and x11.pointer() == pointer


def test_background_acts_through_accessibility_only(live):
    screen, app, _resolver, settings, x11 = live
    x, y = app.centre("editor")
    screen.xdotool("mousemove", str(x), str(y), "click", "1")      # the owner's own focus, before the chat acts
    screen.xdotool("mousemove", "1500", "900")
    time.sleep(0.3)
    desk.set_chat(CHAT, True)
    chat_mode.set_mode(CHAT, "background", settings.desktop_agent)
    permissions = Permissions("confirmed")
    context = make_context(settings, permissions, goal="send it and write ciao")
    kit = tools()
    pointer, front = x11.pointer(), x11.focused_window()
    sent = asyncio.run(kit.click.run(dict(zip(("x", "y"), app.centre("send"))), context))
    assert sent.ok and "Done (background)" in sent.output, sent.output
    assert _settle(app, "sent", 1) and len(permissions.asked) == 1
    typed = asyncio.run(kit.type.run({"text": "ciao è"}, context))
    assert typed.ok and "Done (background)" in typed.output, typed.output
    assert _settle(app, "editor", "ciao è")
    key = asyncio.run(kit.key.run({"keys": "ctrl+s"}, context))
    assert not key.ok and "not possible in background" in key.output
    assert x11.pointer() == pointer                             # the pointer never moved
    assert getattr(x11.focused_window(), "title", None) == getattr(front, "title", None)
    assert app.state()["saved_text"] is None


def test_direct_types_and_saves_through_xdotool(live):
    screen, app, _resolver, settings, x11 = live
    from engine.tools.desktop import modes

    if not modes.takeover_detectable()[0]:
        pytest.skip("this X server has no XInput2")
    settings.desktop_agent.direct_control = True
    x, y = app.centre("editor")
    screen.xdotool("mousemove", str(x), str(y), "click", "1")
    time.sleep(0.3)
    desk.set_chat(CHAT, True)
    chat_mode.set_mode(CHAT, "direct", settings.desktop_agent)
    context = make_context(settings)
    kit = tools()
    typed = asyncio.run(kit.type.run({"text": "diretto"}, context))
    assert typed.ok and "Done (direct)" in typed.output, typed.output
    assert _settle(app, "editor", "diretto")
    saved = asyncio.run(kit.key.run({"keys": "ctrl+s"}, context))
    assert saved.ok, saved.output
    assert _settle(app, "saved_text", "diretto") and x11.held() == ([], [])


def test_the_screenshot_is_a_fenced_frame_of_the_private_display(live):
    from engine.security.guards.injection_guard import OPEN_MARK

    pytest.importorskip("mss")
    _screen, _app, _resolver, settings, _x11 = live
    desk.set_chat(CHAT, True)
    context = make_context(settings)
    started = time.perf_counter()
    result = asyncio.run(tools().shot.run({}, context))
    took = time.perf_counter() - started
    assert result.ok and OPEN_MARK in result.output and "desktop screen" in result.output, result.output
    assert context.services.vision.seen and result.files == []      # DESK-13: the frame is read, then deleted
    root = settings.paths.data_dir.parent                          # the data folder and the workspace
    assert not [path for path in root.rglob("*") if path.suffix in (".png", ".jpg")]
    assert "not checked" not in result.output                  # the private reader read every window
    assert took < 20
