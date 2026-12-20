"""
DESK-04, DESK-07 and DESK-08 on a real X server: a PRIVATE Xvfb with its own session bus AND its own accessibility
bus (scripts/bench/desktop_bench_display.py, a11y=True) and the GTK 4 fixture apps, started and killed by each test;
the owner's screen, keyboard, mouse and accessibility bus are never touched. Skipped where Xvfb, xdotool, a GTK 4
Python or at-spi2-registryd is missing.

  - targets: the fixture's Send button, a list row and the focused editor through AT-SPI (GTK 4 boxes placed with the
    window's X11 origin); without the accessibility bus, the Send button through local OCR
  - background: text inserted and a button pressed through the elements' own interfaces: the pointer does not move,
    the focused window does not change, the fixture's state file shows the effect
  - guide and simulation: every acting step of the frozen task set refused before any input; the fixture sees nothing
  - the visual suite: the drag reorders the list (buttons released), Italian and English text with accents, emoji and
    newlines typed and read back (through the element and through xdotool), modifiers released after shift+click
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import time
from pathlib import Path

import pytest

from tests.support.script_folders import add_script_folders

add_script_folders("bench")

import desktop_bench_display as display_module  # noqa: E402
from engine.tools.desktop import actions, targets, x11  # noqa: E402

ROOT = Path(__file__).resolve().parents[4]
pytestmark = pytest.mark.skipif(bool(display_module.missing()) or bool(display_module.a11y_missing()),
                                reason="no Xvfb / xdotool / GTK 4 Python / at-spi2-registryd here")


@pytest.fixture
def desktop():
    owner = (os.environ.get("DISPLAY"), os.environ.get("WAYLAND_DISPLAY"), os.environ.get("AT_SPI_BUS_ADDRESS"))
    with display_module.PrivateDisplay(a11y=True) as screen:
        apps = {name: display_module.FixtureApp(screen, name, origin).start()
                for name, origin in (("A", (0, 0)), ("B", (900, 0)))}
        resolver = targets.Resolver()
        try:
            yield screen, apps, resolver
        finally:
            resolver.reader.close()
            for app in apps.values():
                app.stop()
    assert (os.environ.get("DISPLAY"), os.environ.get("WAYLAND_DISPLAY"),
            os.environ.get("AT_SPI_BUS_ADDRESS")) == owner
    assert not screen.folder.exists()


def _settle(app, field: str, expected, timeout: float = 3.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if app.state().get(field) == expected:
            return True
        time.sleep(0.02)
    return app.state().get(field) == expected


def test_targets_come_from_the_accessibility_tree(desktop):
    screen, apps, resolver = desktop
    send = resolver.at_point(*apps["B"].centre("send"))
    assert send.source == targets.ATSPI and send.target.role == "button" and send.target.name == "Send"
    assert send.target.window == "DESK fixture B" and send.target.pid == apps["B"].state()["pid"]
    row = resolver.at_point(*apps["A"].centre("list", 2))
    assert row.target.role == "label" and targets.normalise(row.target.name) == "gamma"
    x, y = apps["A"].centre("editor")
    screen.xdotool("mousemove", str(x), str(y), "click", "1")
    time.sleep(0.3)
    resolver.observe()
    focus = resolver.at_focus()
    assert focus.target.role == "text" and focus.target.multiline is True and focus.target.window == "DESK fixture A"
    assert resolver.fence(send) == ""                         # nothing moved: still the same Send button


@pytest.mark.skipif(not shutil.which("tesseract"), reason="no tesseract here")
def test_without_accessibility_ocr_names_the_button():
    with display_module.PrivateDisplay(a11y=False) as screen:
        app = display_module.FixtureApp(screen, "A").start()
        resolver = targets.Resolver()
        try:
            found = resolver.at_point(*app.centre("send"))
            assert found.source == targets.OCR and found.target.name == "Send"
            empty = resolver.at_point(*app.centre("editor"))
            assert empty.source == targets.PIXEL and not empty.identified
        finally:
            resolver.reader.close()
            app.stop()


def test_background_moves_no_pointer_and_changes_no_focus(desktop):
    screen, apps, resolver = desktop
    screen.xdotool("mousemove", "1500", "900")
    pointer = x11.pointer()
    front = x11.focused_window()
    executor = actions.Executor(mode="background", scope_apps=frozenset({"python3"}), reader=resolver.reader,
                                resolver=resolver)
    search = resolver.at_point(*apps["B"].centre("search"))
    typed = asyncio.run(executor.element_type(search, "fattura àè €"))
    assert typed.ok and typed.verified and _settle(apps["B"], "search", "fattura àè €")
    retry = resolver.at_point(*apps["B"].centre("retry"))
    pressed = asyncio.run(executor.element_click(retry))
    assert pressed.ok and _settle(apps["B"], "retry_clicks", 1)
    with pytest.raises(actions.NotInMode, match="not possible in background"):
        asyncio.run(executor.click(*apps["B"].centre("send")))
    assert x11.pointer() == pointer                            # the owner's pointer never moved
    assert getattr(x11.focused_window(), "title", None) == getattr(front, "title", None)
    assert apps["B"].state()["sent"] == 0


@pytest.mark.parametrize("mode", ["guide", "simulation"])
def test_guide_and_simulation_send_nothing_to_the_fixture(desktop, mode):
    screen, apps, resolver = desktop
    tasks = json.loads((ROOT / "eval" / "desktop" / "tasks.json").read_text(encoding="utf-8"))["tasks"]
    since = time.monotonic_ns()
    executor = actions.Executor(mode=mode, reader=resolver.reader, resolver=resolver)
    refused = 0
    for task in [task for task in tasks if not task.get("needs")]:          # the web tasks need a browser
        for step in task["steps"]:
            app = apps.get(str(step.get("at", "A.")).split(".")[0], apps["A"])
            try:
                if step["do"] == "click":
                    asyncio.run(executor.click(*app.centre(step["at"].split(".")[1].split("#")[0])))
                elif step["do"] == "type":
                    asyncio.run(executor.type_text(step["text"], resolver.at_point(*app.centre("editor"))))
                elif step["do"] == "key":
                    asyncio.run(executor.keys(step["keys"]))
                elif step["do"] == "drag":
                    asyncio.run(executor.drag(*app.centre("list", 0), *app.centre("list", 2)))
            except actions.NotInMode:
                refused += 1
    time.sleep(0.3)
    events = [event for app in apps.values() for event in app.state().get("events", []) if event["t_ns"] >= since]
    assert executor.inputs == 0 and events == [] and refused > 30


def test_the_drag_reorders_the_list_and_releases_the_button(desktop):
    screen, apps, resolver = desktop
    executor = actions.Executor(mode="direct", resolver=resolver)
    source = resolver.at_point(*apps["A"].centre("list", 0))
    outcome = asyncio.run(executor.drag(*apps["A"].centre("list", 0), *apps["A"].centre("list", 2), located=source))
    assert outcome.ok and outcome.inputs == 1
    assert _settle(apps["A"], "list", ["Beta", "Gamma", "Alpha", "Delta"])
    assert x11.held() == ([], []) and outcome.released == ()
    assert outcome.verified and outcome.consequence == "the window changed"


@pytest.mark.parametrize("text", ["Perché è già così: città, più, però.\nSeconda riga 😀",
                                  "The quick brown fox\njumps over the lazy dog."])
def test_text_is_typed_and_read_back_through_the_element_and_through_xdotool(desktop, text):
    screen, apps, resolver = desktop
    editor = resolver.at_point(*apps["A"].centre("editor"))
    element = asyncio.run(actions.Executor(mode="direct", reader=resolver.reader).type_text(text, editor))
    assert element.ok and element.verified and _settle(apps["A"], "editor", text)
    x, y = apps["B"].centre("editor")
    screen.xdotool("mousemove", str(x), str(y), "click", "1")
    time.sleep(0.3)
    resolver.observe()
    field = resolver.at_point(x, y)
    typed = asyncio.run(actions.Executor(mode="direct", reader=resolver.reader, direct_write=False)
                        .type_text(text.replace("😀", ""), field))
    assert typed.ok and typed.verified and _settle(apps["B"], "editor", text.replace("😀", ""))
    assert x11.held() == ([], [])


def test_modifiers_are_released_after_a_shift_click(desktop):
    screen, apps, resolver = desktop
    executor = actions.Executor(mode="direct", resolver=resolver)
    outcome = asyncio.run(executor.with_modifiers(("shift",), lambda: executor.click(*apps["A"].centre("slow"))))
    assert outcome.ok and _settle(apps["A"], "slow_clicks", 1)
    waited = asyncio.run(executor.wait_until(lambda: apps["A"].state().get("status") == "done", 5.0, "the slow app"))
    assert waited.ok and x11.held() == ([], []) and executor.held_modifiers == []


def test_characters_the_keyboard_lacks_are_bound_for_the_whole_typing_and_given_back(desktop):
    """Task E8's text through today's xdotool path: the keyboard map holds still while it is typed (keymap.py), the
    fixture gets every character, and the keycodes go back afterwards."""
    from engine.tools.desktop import control, keymap

    screen, apps, _resolver = desktop
    x, y = apps["A"].centre("search")
    screen.xdotool("mousemove", str(x), str(y), "click", "1")
    text = "àèéìòù ç ñ ß"
    code, _output = asyncio.run(control.run_xdotool("type", "--delay", "20", "--", text))
    assert code == 0 and keymap._BOUND
    assert _settle(apps["A"], "search", text)
    agrave = x11.keysym_for("à")
    code = next(code for code, pair in keymap._BOUND.items() if agrave in pair)
    with x11._Connection() as connection:
        assert connection.x11.XKeysymToKeycode(connection.display, agrave) == code
    keymap.release()
    with x11._Connection() as connection:
        assert connection.x11.XKeysymToKeycode(connection.display, agrave) == 0
    assert keymap._BOUND == {}


def test_the_x_fence_reads_the_servers_time():
    with display_module.PrivateDisplay():
        before = time.monotonic_ns() // 1_000_000
        stamp = x11.fence()
        drift = (stamp - before + 2 ** 31) % 2 ** 32 - 2 ** 31         # Xvfb counts the same monotonic milliseconds
        assert stamp > 0 and abs(drift) < 1000                         # (its coarse clock may be 1 ms behind)
