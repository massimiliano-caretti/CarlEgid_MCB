"""
Capture of the frontmost window (engine/tools/desktop/window_capture.py, take_screenshot window=true), with fakes:

  - detection from the session (X11 / sway / Hyprland / GNOME) and the programs installed; none on other systems;
  - each backend runs argv programs (never a shell) and saves the window; a backend that fails gives way to the next;
  - nothing usable: a clear message with what to install and the web interface's "Capture a window";
  - take_screenshot(window=true) uses it (its own permission text), without window it is the whole screen as before.
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

from engine.tools.desktop import window_capture as wc


def which_of(*names):
    return lambda name: f"/usr/bin/{name}" if name in names else None


def test_detection_follows_the_session_and_the_programs():
    x11 = {"DISPLAY": ":0", "XDG_SESSION_TYPE": "x11"}
    assert wc.detect(x11, which_of("xdotool", "import", "maim"), "linux") == [wc.X11_IMPORT, wc.X11_MAIM]
    assert wc.detect(x11, which_of("import"), "linux") == []                          # no xdotool: no window id
    assert wc.detect(x11, which_of("xdotool", "import", "gnome-screenshot"), "linux") == [wc.X11_IMPORT, wc.GNOME]
    sway = {"WAYLAND_DISPLAY": "wayland-1", "SWAYSOCK": "/run/sway.sock"}
    assert wc.detect(sway, which_of("swaymsg", "grim", "xdotool", "import"), "linux") == [wc.SWAY]   # no X11 on Wayland
    hypr = {"WAYLAND_DISPLAY": "wayland-1", "HYPRLAND_INSTANCE_SIGNATURE": "abc"}
    assert wc.detect(hypr, which_of("hyprctl", "grim"), "linux") == [wc.HYPRLAND]
    gnome_wayland = {"WAYLAND_DISPLAY": "wayland-0", "XDG_CURRENT_DESKTOP": "ubuntu:GNOME"}
    assert wc.detect(gnome_wayland, which_of("gnome-screenshot"), "linux") == [wc.GNOME]
    assert wc.detect({"WAYLAND_DISPLAY": "w"}, which_of("grim"), "linux") == []        # KDE etc.: the browser picker
    assert wc.detect(x11, which_of("xdotool", "import"), "windows") == []
    assert wc.detect(x11, which_of("xdotool", "import"), "macos") == []


class FakeRunner:
    """Answers like the programs; the capture programs write the target file."""

    def __init__(self, answers):
        self.answers, self.calls = answers, []

    async def __call__(self, argv):
        assert isinstance(argv, list) and all(isinstance(part, str) for part in argv)     # argv, never a shell line
        self.calls.append(argv)
        code, out = self.answers.get(argv[0], (127, "not found"))
        if code == 0 and argv[0] in ("import", "maim", "grim", "gnome-screenshot"):
            from pathlib import Path

            Path(argv[-1]).write_bytes(b"\x89PNG fake")
        return code, out


def test_x11_capture_uses_the_active_window(tmp_path):
    run = FakeRunner({"xdotool": (0, "52428807\n"), "import": (0, "")})
    target = tmp_path / "w.png"
    outcome = asyncio.run(wc.capture_active_window(target, backends=[wc.X11_IMPORT], run=run))
    assert outcome.ok and outcome.backend == wc.X11_IMPORT and target.exists()
    assert run.calls == [["xdotool", "getactivewindow"], ["import", "-window", "52428807", str(target)]]


def test_sway_and_hyprland_capture_the_focused_rectangle(tmp_path):
    tree = {"type": "root", "nodes": [{"type": "output", "nodes": [
        {"type": "con", "focused": False, "rect": {"x": 0, "y": 0, "width": 10, "height": 10}},
        {"type": "con", "focused": True, "rect": {"x": 100, "y": 50, "width": 800, "height": 600}}]}]}
    run = FakeRunner({"swaymsg": (0, json.dumps(tree)), "grim": (0, "")})
    assert asyncio.run(wc.capture_active_window(tmp_path / "s.png", backends=[wc.SWAY], run=run)).ok
    assert run.calls[-1] == ["grim", "-g", "100,50 800x600", str(tmp_path / "s.png")]
    run = FakeRunner({"hyprctl": (0, json.dumps({"at": [5, 6], "size": [300, 200]})), "grim": (0, "")})
    assert asyncio.run(wc.capture_active_window(tmp_path / "h.png", backends=[wc.HYPRLAND], run=run)).ok
    assert run.calls[-1] == ["grim", "-g", "5,6 300x200", str(tmp_path / "h.png")]


def test_a_failing_backend_gives_way_and_nothing_usable_says_what_to_do(tmp_path):
    run = FakeRunner({"xdotool": (1, "Can't open display"), "gnome-screenshot": (0, "")})
    outcome = asyncio.run(wc.capture_active_window(tmp_path / "g.png", backends=[wc.X11_MAIM, wc.GNOME], run=run))
    assert outcome.ok and outcome.backend == wc.GNOME
    outcome = asyncio.run(wc.capture_active_window(tmp_path / "n.png", backends=[], run=FakeRunner({})))
    assert not outcome.ok and "Capture a window" in outcome.error and "grim" in outcome.error


class FakeVision:
    def __init__(self):
        self.paths = []

    async def describe_path(self, path, question):
        self.paths.append((path.name, question))
        return "a terminal window"


def _context(tmp_path, vision):
    async def emit(event):
        return None

    from engine.tools.framework.base import ToolContext

    settings = SimpleNamespace(paths=SimpleNamespace(workspace_dir=tmp_path))
    return ToolContext(conversation_id="c", model_name="m", services=SimpleNamespace(vision=vision, settings=settings),
                       emit=emit)


def test_take_screenshot_window_mode(tmp_path, monkeypatch):
    from engine.tools.desktop.control import TakeScreenshotTool

    tool = TakeScreenshotTool()
    assert "window" in tool.input_schema["properties"]
    assert tool.permission_summary({"window": True}) != tool.permission_summary({})
    vision = FakeVision()

    async def fake_capture(target, **kwargs):
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"png")
        return wc.CaptureOutcome(True, wc.X11_IMPORT)

    monkeypatch.setattr(wc, "capture_active_window", fake_capture)
    result = asyncio.run(tool.run({"window": True}, _context(tmp_path, vision)))
    assert result.ok and "a terminal window" in result.output and vision.paths[0][0].startswith("window_")

    async def no_capture(target, **kwargs):
        return wc.CaptureOutcome(False, error="no window-capture program. " + wc.INSTALL_HINT)

    monkeypatch.setattr(wc, "capture_active_window", no_capture)
    result = asyncio.run(tool.run({"window": True}, _context(tmp_path, vision)))
    assert not result.ok and "take_screenshot without window" in result.output
