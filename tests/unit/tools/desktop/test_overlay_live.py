"""
DESK-05's acceptance on a real X server: a PRIVATE Xvfb with its own bus (scripts/bench/desktop_bench_display.py),
started and killed by each test, a static GTK 4 app (no caret, no animation: its frames are stable) and the real
overlay program (engine/tools/desktop/overlay_x11.py, override-redirect, empty input shape). The owner's screen is
never touched. Skipped where Xvfb, xdotool, a GTK 4 Python or the overlay's system Python with pycairo is missing.

  - BLOCKING: a frame grabbed for the model with the ink on (pointer, arrow, box, circle, highlight, note and the
    floating bar) is byte for byte the frame with the overlay off; the raw screen does hold the ink (the negative
    control: the test would see it)
  - BLOCKING: a click through the ink reaches the app under it
  - a stop hides the ink at once; the owner's shortcut clears the board
  - the numbers: draw latency, idle CPU, memory of the overlay program (printed; -s to see them)
"""

from __future__ import annotations

import hashlib
import json
import os
import time
from types import SimpleNamespace

import pytest

from tests.support.script_folders import add_script_folders

add_script_folders("bench")

import desktop_bench_display as display_module  # noqa: E402
from engine.tools.desktop import overlay, overlay_window  # noqa: E402
from engine.tools.desktop import stop as desktop_stop  # noqa: E402
from engine.tools.desktop import x11_image  # noqa: E402

pytestmark = pytest.mark.skipif(bool(display_module.missing()), reason="no Xvfb / xdotool / GTK 4 Python here")
SCREEN = (1280, 720)
BAR_STRIP = 140                                           # the floating bar's first place: the top centre

STATIC_APP = r'''
import json, os, sys
import gi
gi.require_version("Gtk", "4.0")
from gi.repository import GLib, Gtk
STATE = sys.argv[1]
data = {"sent": 0, "ready": False}
def write():
    with open(STATE + ".part", "w") as out:
        out.write(json.dumps(data))
    os.replace(STATE + ".part", STATE)
def build(app):
    window = Gtk.ApplicationWindow(application=app, title="DESK05 ink fixture")
    window.set_default_size(600, 400)
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=20)
    box.append(Gtk.Label(label="Invoice March: total due 1 234,56 EUR"))
    button = Gtk.Button(label="Send")
    def sent(_button):
        data["sent"] += 1
        write()
    button.connect("clicked", sent)
    box.append(button)
    window.set_child(box)
    window.present()
    def laid_out():
        ok, rect = button.compute_bounds(window)
        if not ok or rect.get_width() <= 0:
            return True
        native = window.get_native()
        dx, dy = native.get_surface_transform()
        data["button"] = [round(rect.get_x() + dx + rect.get_width() / 2), round(rect.get_y() + dy + rect.get_height() / 2)]
        data["ready"] = True
        write()
        return False
    GLib.timeout_add(100, laid_out)
app = Gtk.Application(application_id=None, flags=0)
app.connect("activate", build)
app.run([])
'''


def _hash(image) -> str:
    return hashlib.sha256(image.tobytes()).hexdigest()


def _frame() -> str:
    return _hash(x11_image.grab(0, 0, *SCREEN))


def _raw() -> str:
    return _hash(x11_image.raw_grab(0, 0, *SCREEN))


def _state(path) -> dict:
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return {}


def _until(check, timeout: float = 10.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if check():
            return True
        time.sleep(0.05)
    return False


def _settings(**fields):
    section = {"enabled": True, "overlay": True, "overlay_window": "auto", "overlay_speed": "balanced",
               "overlay_keys": "clear=ctrl+alt+k bar=ctrl+alt+b", "overlay_tray": False, **fields}
    return SimpleNamespace(desktop_agent=SimpleNamespace(**section))


def _cpu_ticks(pid: int) -> int:
    fields = open(f"/proc/{pid}/stat").read().rsplit(")", 1)[1].split()
    return int(fields[11]) + int(fields[12])                  # utime + stime


def _memory_kib(pid: int) -> tuple[int, int]:
    """(RSS, PSS): PSS counts the shared libraries (GTK, cairo) by their share only."""
    found = {}
    for line in open(f"/proc/{pid}/smaps_rollup"):
        name, _, rest = line.partition(":")
        if name in ("Rss", "Pss"):
            found[name] = int(rest.split()[0])
    return found.get("Rss", 0), found.get("Pss", 0)


@pytest.fixture
def desktop():
    owner = (os.environ.get("DISPLAY"), os.environ.get("WAYLAND_DISPLAY"))
    overlay.BOARD.__init__()
    with display_module.PrivateDisplay(screen=SCREEN) as screen:
        screen.xdotool("mousemove", str(SCREEN[0] - 5), str(SCREEN[1] - 5))   # the pointer never in the app
        program = screen.folder / "static_app.py"
        program.write_text(STATIC_APP, encoding="utf-8")
        state = screen.folder / "state.json"
        screen.spawn([display_module.GTK_PYTHON, str(program), str(state)], screen.folder / "app.log")
        assert _until(lambda: _state(state).get("ready")), "the static app did not start"
        time.sleep(0.8)                                       # its first frames settled
        try:
            yield screen, state
        finally:
            overlay.shutdown()
            overlay.BOARD.__init__()
    assert (os.environ.get("DISPLAY"), os.environ.get("WAYLAND_DISPLAY")) == owner
    desktop_stop._SWITCHES.clear()


def _start(screen, **fields):
    overlay.BOARD.settings = _settings(**fields)
    overlay_window.ensure(overlay.BOARD.settings, overlay.BOARD, env=screen.child_env(), wait=True)
    if overlay.BOARD.window is None:
        pytest.skip(f"the overlay program cannot run here: {overlay.BOARD.x11_why}")
    return overlay.BOARD.window


def _ink_on(button) -> None:
    x, y = button
    overlay.BOARD.set_status(mode="guide", next={"key": overlay.CLICK, "params": {"name": "Send"}})
    overlay.BOARD.put([
        {"kind": "pointer", "x": x, "y": y, "label": {"key": overlay.CLICK, "params": {"name": "Send"}}},
        {"kind": "arrow", "x": x + 400, "y": y + 250, "x2": x + 10, "y2": y + 10},
        {"kind": "box", "x": x - 120, "y": y - 30, "w": 240, "h": 60},
        {"kind": "circle", "x": x, "y": y, "r": 36},
        {"kind": "highlight", "x": 20, "y": 20, "w": 500, "h": 60},
        {"kind": "note", "x": 640, "y": 300, "text": {"key": overlay.TYPE, "params": {"text": "March"}}},
    ])


def test_frames_for_the_model_are_identical_with_the_ink_on_and_off(desktop):
    screen, state = desktop
    off = _frame()
    assert _frame() == off, "the fixture's frames are not stable: no comparison is possible"
    window = _start(screen)
    assert window.info.get("redirected") is True              # Xvfb has no compositing manager
    _ink_on(_state(state)["button"])
    assert _until(lambda: len(window.draw_ms) >= 2), "the overlay never drew"
    time.sleep(0.2)
    assert _raw() != off, "the ink is not on the screen: the comparison would prove nothing"
    for _ in range(3):                                        # every grab, not the first only
        assert _frame() == off
        assert _raw() != off                                  # the ink came back after the frame
    print(f"\nDESK-05 frames: identical with the ink on/off; hide ack {sorted(window.hide_ms)} ms")


def test_take_screenshot_never_shows_the_ink_to_the_model(desktop, monkeypatch, tmp_path):
    mss = pytest.importorskip("mss")
    import asyncio

    from engine.tools.desktop import control, deskd_screenshot

    screen, state = desktop
    seen = []

    class Vision:
        async def describe_path(self, path, question):
            seen.append(path.read_bytes())
            return "ok"

    async def no_helper(_context):
        return None

    monkeypatch.setattr(deskd_screenshot, "capture", no_helper)
    (tmp_path / "outputs").mkdir()
    context = SimpleNamespace(services=SimpleNamespace(vision=Vision(), settings=None), workspace=tmp_path,
                              conversation_id="")
    asyncio.run(control.TakeScreenshotTool().run({}, context))
    window = _start(screen)
    _ink_on(_state(state)["button"])
    assert _until(lambda: len(window.draw_ms) >= 2)
    time.sleep(0.2)
    asyncio.run(control.TakeScreenshotTool().run({}, context))
    with mss.mss() as grabber:
        raw = bytes(grabber.grab(grabber.monitors[0]).rgb)
    assert len(seen) == 2 and seen[0] == seen[1]
    assert raw                                                # the screen itself could be read


def test_a_click_through_the_ink_reaches_the_app(desktop):
    screen, state = desktop
    window = _start(screen)
    button = _state(state)["button"]
    _ink_on(button)
    assert _until(lambda: len(window.draw_ms) >= 2)
    time.sleep(0.2)
    screen.xdotool("mousemove", str(button[0]), str(button[1]), "click", "1")
    assert _until(lambda: _state(state).get("sent") == 1, 5.0), "the click stopped on the ink"
    screen.xdotool("mousemove", str(SCREEN[0] - 5), str(SCREEN[1] - 5))


def test_a_stop_hides_the_ink_at_once_and_the_shortcut_clears_it(desktop):
    screen, state = desktop
    below = _below_bar()
    window = _start(screen)
    _ink_on(_state(state)["button"])
    assert _until(lambda: len(window.draw_ms) >= 2)
    assert "clear" in window.info.get("keys", []), window.info
    screen.xdotool("key", "ctrl+alt+k")                     # the owner's shortcut, grabbed by the overlay program
    assert _until(lambda: not overlay.BOARD.items, 5.0), "the shortcut did not clear the ink"
    _ink_on(_state(state)["button"])
    time.sleep(0.2)
    assert _below_bar() != below
    sent = len(window.draw_ms)
    desktop_stop.switch_for("x11:test").trip("button")
    assert not overlay.BOARD.items
    assert _until(lambda: _below_bar() == below, 2.0), "the ink stayed on the screen after the stop"
    assert _until(lambda: len(window.draw_ms) > sent, 2.0)
    print(f"\nDESK-05 stop: board cleared in {overlay.BOARD.last_stop_ms} ms, the X server without the ink "
          f"{window.draw_ms[-1]} ms after the stop")


def _below_bar() -> str:
    """The raw screen under the floating bar's strip: after a stop the bar stays (it says "Stopped"), the ink goes."""
    return _hash(x11_image.raw_grab(0, BAR_STRIP, SCREEN[0], SCREEN[1] - BAR_STRIP))


def test_measurements_draw_latency_idle_cpu_memory(desktop):
    screen, state = desktop
    window = _start(screen)
    pid = window.process.pid
    button = _state(state)["button"]
    for step in range(20):
        overlay.BOARD.put([{"kind": "pointer", "x": button[0] + step, "y": button[1], "id": "pointer"},
                           {"kind": "box", "x": 50 + step, "y": 50, "w": 300, "h": 120, "id": "box"}])
        time.sleep(0.03)
    assert _until(lambda: len(window.draw_ms) >= 20)
    draws = sorted(window.draw_ms)[1:]                       # the first draw loads the fonts
    time.sleep(0.5)
    before, started = _cpu_ticks(pid), time.monotonic()
    time.sleep(3.0)
    idle = (_cpu_ticks(pid) - before) / os.sysconf("SC_CLK_TCK") / (time.monotonic() - started) * 100
    rss, pss = _memory_kib(pid)
    median = draws[len(draws) // 2]
    print(f"\nDESK-05 overlay: draw ack median {median:.2f} ms, max {draws[-1]:.2f} ms over {len(draws)}; "
          f"idle CPU {idle:.2f} %; RSS {rss / 1024:.1f} MiB, PSS {pss / 1024:.1f} MiB")
    assert median < 50
    assert idle < 1.0
    assert rss < 160 * 1024
