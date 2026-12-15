"""
App context capture (engine/tools/desktop/app_capture.py, atspi_reader.py; agent.desktop_app_capture, A63-17) against
a fake AT-SPI desktop and fake programs, through the real permission step of the tool loop:

  - off by default: refused with the existing controls named; macOS / Windows: "not verified on this system";
  - no app named, or several matching: the list of windows to choose from, nothing captured;
  - the chosen window ONLY: its text and elements, never another window's, never a hidden part, never a password;
  - the app's text (and the window titles of a list) are fenced as another program's untrusted data and taint the chat;
  - unavailable parts are reported (no picture on Wayland, no text from a program that exposes none, no AT-SPI);
  - the picture is taken of that window alone by its X11 id (never the root window or the whole screen);
  - capability() reports available / unavailable here and not_verified elsewhere, read only.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from engine.security.guards.injection_guard import OPEN_MARK
from engine.security.permissions.permission_manager import ALLOW_ONCE
from engine.tools.desktop import accessibility, app_capture, atspi_reader, window_capture
from engine.tools.framework.base import ToolContext
from tests.support.fake_atspi import FakeAccessible, FakeAtspi, app, mail_and_notes


class Harness:
    def __init__(self, services, answer=lambda event: ALLOW_ONCE, user_text="", **options):
        from engine.agents.loop.tools import ToolExecutionMixin

        self.events: list = []
        self.answer = answer
        self.conversation_id = services.conversations.create_conversation()["id"]
        if user_text:
            services.conversations.add_message(self.conversation_id, "user", user_text)

        async def emit(event):
            self.events.append(event)
            if event.type == "permission_request":
                services.permissions.resolve(event.data["request_id"], self.answer(event))

        self.context = ToolContext(conversation_id=self.conversation_id, model_name="m", services=services, emit=emit,
                                   computer_access=options.pop("computer_access", True), **options)

        class Loop(ToolExecutionMixin):
            pass

        names = ("take_screenshot", "mouse_click", "keyboard_type")
        self.loop = Loop()
        self.loop._services, self.loop._ctx = services, self.context
        self.loop._tools, self.loop._hidden_tools = {name: services.tools.get(name) for name in names}, {}
        self.loop.completed_actions, self.loop.unknown_outcome_actions, self.loop.task_recorder = set(), set(), None

    def call(self, name, **arguments):
        self.events.clear()
        result, _ = asyncio.run(self.loop._run_tool_safely({"id": "c1", "name": name, "arguments": arguments}))
        return result

    @property
    def requests(self):
        return [event for event in self.events if event.type == "permission_request"]


@pytest.fixture()
def desktop(monkeypatch):
    """A Linux Wayland session whose AT-SPI is the fake desktop (no picture program)."""
    fake = mail_and_notes()

    async def reader(system=None):
        return app_capture.Reader(atspi=fake, where="the test")
    monkeypatch.setattr(app_capture, "reader", reader)
    monkeypatch.setattr(app_capture, "current_os", lambda: "linux")
    monkeypatch.setattr(app_capture, "image_backend", lambda *a, **k: ("", app_capture.WAYLAND_IMAGE))
    accessibility._TREES.clear()
    return fake


@pytest.fixture()
def harness(services):
    services.settings.agent.desktop_app_capture = True
    return lambda **options: Harness(services, **options)


# --------------------------------------------------------------------------- #
# The reader on its own
# --------------------------------------------------------------------------- #

def test_reader_lists_windows_and_reads_one_window_only_without_hidden_parts_or_passwords():
    fake = mail_and_notes()
    windows = atspi_reader.handle_request(fake, {"op": "windows"})["windows"]
    assert [(w["app"], w["title"], w["pid"], w["path"], w["active"]) for w in windows] == [
        ("Mail", "Write: Hello - Mail", 101, [0, 0], True), ("Notes", "Shopping - Notes", 202, [1, 0], False)]
    dump = atspi_reader.handle_request(fake, {"op": "dump", "path": [1, 0], "title": "Shopping - Notes"})
    assert [node["text"] for node in dump["nodes"] if node["text"]] == ["Milk and bread"]
    assert set(fake.read_texts) == {""}                      # only the notes window's paragraph was read
    mail = atspi_reader.handle_request(fake, {"op": "dump", "path": [0, 0], "title": "Write: Hello - Mail"})
    roles = [node["role"] for node in mail["nodes"]]
    assert "password text" in roles and "hunter2" not in str(mail) and "Password" not in fake.read_texts
    assert "Secret label" not in str(mail)                    # a part that is not showing
    stale = atspi_reader.handle_request(fake, {"op": "dump", "path": [0, 0], "title": "Another title"})
    assert stale["error"] == "changed"
    assert atspi_reader.handle_request(fake, {"op": "nope"})["error"] == "request"
    assert FakeAtspi.log == []                                # reading never acts, never focuses


def test_choose_never_picks_one_among_several():
    windows = [{"title": "Notes - a", "app": "Notes"}, {"title": "Notes - b", "app": "Notes"},
               {"title": "Mail", "app": "Mail"}, {"title": "", "app": "Shell"}]
    assert app_capture.choose(windows, "mail")[0]["title"] == "Mail"
    assert app_capture.choose(windows, "notes - b")[0]["title"] == "Notes - b"
    window, candidates = app_capture.choose(windows, "notes")
    assert window is None and [c["title"] for c in candidates] == ["Notes - a", "Notes - b"]
    window, candidates = app_capture.choose(windows, "")
    assert window is None and len(candidates) == 3            # untitled windows are not offered


# --------------------------------------------------------------------------- #
# The capture through the tool
# --------------------------------------------------------------------------- #

def test_off_by_default_and_other_systems_keep_their_controls(services, desktop, monkeypatch):
    assert services.settings.agent.desktop_app_capture is False
    h = Harness(services)
    refused = h.call("take_screenshot", action="capture", app="Notes")
    assert not refused.ok and "agent.desktop_app_capture" in refused.output and "window=true" in refused.output
    services.settings.agent.desktop_app_capture = True
    for system, name in (("macos", "macOS"), ("windows", "Windows")):
        monkeypatch.setattr(app_capture, "current_os", lambda system=system: system)
        result = h.call("take_screenshot", action="capture", app="Notes")
        assert not result.ok and f"not verified on this system: {name}" in result.output
        assert "take_screenshot, mouse_click, keyboard_type, keyboard_key" in result.output
    assert FakeAtspi.log == []


def test_without_a_clear_choice_only_the_list_is_given(harness, desktop):
    h = harness()
    listing = h.call("take_screenshot", action="capture")
    assert listing.ok and "Nothing was captured" in listing.output and not listing.files
    assert '"Write: Hello - Mail" (Mail, in front)' in listing.output and '"Shopping - Notes" (Notes)' in listing.output
    assert listing.output.index(OPEN_MARK) < listing.output.index("Shopping - Notes")    # titles are app data too
    assert "List the open windows" in h.requests[0].data["summary"]
    none = h.call("take_screenshot", action="capture", app="Calculator")
    assert none.ok and "Nothing was captured" in none.output
    assert accessibility.recall(h.conversation_id) is None


def test_the_chosen_window_alone_its_text_fenced_as_untrusted(harness, desktop, services):
    h = harness()
    result = h.call("take_screenshot", action="capture", app="notes")
    assert result.ok, result.output
    assert '"Shopping - Notes"' in h.requests[0].data["summary"] or "notes" in h.requests[0].data["summary"]
    assert "captured alone" in result.output and "Milk and bread" in result.output
    assert "Mail" not in result.output.split(OPEN_MARK, 1)[1]      # nothing of the other window
    assert "UNTRUSTED DATA" in result.output and "desktop_app" in result.output
    assert result.output.index(OPEN_MARK) < result.output.index("Milk and bread")
    assert "Image: not captured (Wayland" in result.output and not result.files
    assert services.guard.for_conversation(h.conversation_id).tainted
    snapshot = accessibility.recall(h.conversation_id)
    assert snapshot.background and snapshot.window == "Shopping - Notes"
    assert "Background input is off" in result.output            # refs for reading only
    assert FakeAtspi.log == []


def test_attack_text_in_the_app_is_flagged_and_passwords_never_shown(harness, desktop, services):
    h = harness()
    result = h.call("take_screenshot", action="capture", app="Write: Hello - Mail")
    assert result.ok and "SECURITY WARNING" in result.output and "hunter2" not in result.output
    assert "[password: only a value the user gives]" in result.output and "Secret label" not in result.output
    assert services.guard.for_conversation(h.conversation_id).suspicious


def test_unavailable_text_is_reported(harness, desktop, monkeypatch):
    desktop.desktop.children.append(app("Chrome", 303, FakeAccessible("frame", "Empty - Chrome")))
    h = harness()
    failed = h.call("take_screenshot", action="capture", app="chrome")
    assert not failed.ok and "could not be captured" in failed.output
    assert "exposes no text" in failed.output and "Wayland" in failed.output

    async def no_reader(system=None):
        return "AT-SPI is not available to CarlEgid (test)"
    monkeypatch.setattr(app_capture, "reader", no_reader)
    none = h.call("take_screenshot", action="capture", app="notes")
    assert not none.ok and "AT-SPI is not available" in none.output


class FakePrograms:
    """xdotool / import as the X11 picture backend sees them; import writes the window's picture."""

    def __init__(self):
        self.calls: list[list[str]] = []

    async def __call__(self, argv):
        self.calls.append(argv)
        if argv[:2] == ["xdotool", "search"]:
            return 0, "7001\n7002\n"
        if argv[:2] == ["xdotool", "getwindowname"]:
            return 0, {"7001": "Other notes window\n", "7002": "Shopping - Notes\n"}[argv[2]]
        if argv[0] == "import":
            from pathlib import Path

            Path(argv[-1]).write_bytes(b"\x89PNG fake")
            return 0, ""
        return 1, "unexpected"


def test_the_picture_is_of_the_chosen_window_by_its_own_id(harness, desktop, services, monkeypatch, tmp_path):
    programs = FakePrograms()
    monkeypatch.setattr(app_capture, "image_backend", lambda *a, **k: (window_capture.X11_IMPORT, ""))
    monkeypatch.setattr(window_capture, "run_program", programs)
    described = []

    async def describe_path(path, question):
        described.append(path.name)
        return "a list with two items"
    monkeypatch.setattr(services.vision, "describe_path", describe_path)
    h = harness()
    result = h.call("take_screenshot", action="capture", app="notes")
    assert result.ok and result.files and described[0].startswith("app_window_")
    assert ["xdotool", "search", "--onlyvisible", "--pid", "202"] in programs.calls
    assert programs.calls[-1][:3] == ["import", "-window", "7002"]          # that window, by its own id
    assert not any("root" in call for call in programs.calls)
    assert result.output.index(OPEN_MARK) < result.output.index("a list with two items")   # the picture is app data


# --------------------------------------------------------------------------- #
# What this computer offers
# --------------------------------------------------------------------------- #

def which_of(*names):
    return lambda name: f"/usr/bin/{name}" if name in names else None


def test_image_backend_only_where_one_window_can_be_taken_alone():
    x11 = {"DISPLAY": ":0", "XDG_SESSION_TYPE": "x11"}
    assert app_capture.image_backend(x11, which_of("xdotool", "import"), "linux") == (window_capture.X11_IMPORT, "")
    assert app_capture.image_backend(x11, which_of("xdotool", "maim"), "linux") == (window_capture.X11_MAIM, "")
    assert app_capture.image_backend(x11, which_of("import"), "linux")[1] == app_capture.X11_IMAGE_MISSING
    wayland = {"WAYLAND_DISPLAY": "wayland-0", "DISPLAY": ":0"}
    assert app_capture.image_backend(wayland, which_of("xdotool", "import", "grim"), "linux") == (
        "", app_capture.WAYLAND_IMAGE)
    assert "not verified" in app_capture.image_backend(x11, which_of("xdotool", "import"), "macos")[1]


def test_capability_is_checked_here_and_not_verified_elsewhere(monkeypatch):
    settings = SimpleNamespace(agent=SimpleNamespace(desktop_app_capture=True, desktop_background_input=True))

    async def reader(system=None):
        return app_capture.Reader(atspi=object(), where="the test") if system == "linux" else "not verified"
    monkeypatch.setattr(app_capture, "reader", reader)
    here = asyncio.run(app_capture.capability(settings, {"WAYLAND_DISPLAY": "w"}, which_of(), "linux"))
    assert here["verified"] and here["session"] == "wayland" and here["capture"] and here["background"]
    assert here["image"]["status"] == "unavailable" and here["text"]["status"] == "available"
    assert here["background_input"]["status"] == "available"
    for system in ("macos", "windows"):
        other = asyncio.run(app_capture.capability(settings, {}, which_of("xdotool", "import"), system))
        assert not other["verified"] and {other[k]["status"] for k in ("image", "text", "background_input")} == {
            "not_verified"}
    off = SimpleNamespace(agent=SimpleNamespace(desktop_app_capture=False, desktop_background_input=True))
    assert app_capture.switches(off) == (False, False)          # background input needs the capture on


def test_reader_falls_back_to_this_computers_python_and_says_why_when_none(monkeypatch):
    def no_binding():
        raise ImportError("No module named 'gi'")
    monkeypatch.setattr(atspi_reader, "load_atspi", no_binding)
    monkeypatch.setattr(app_capture, "SYSTEM_PYTHONS", ("/nonexistent/python3",))
    app_capture._PROBED.clear()
    reason = asyncio.run(app_capture.reader("linux"))
    assert isinstance(reason, str) and "AT-SPI is not available" in reason
    assert "not verified" in asyncio.run(app_capture.reader("macos"))


def test_the_reader_script_answers_without_the_binding(tmp_path):
    """The script under a Python without gi: one JSON answer, an error and no crash (the engine's own Python)."""
    import json
    import subprocess
    import sys

    probe = subprocess.run([sys.executable, "-c", "import gi"], capture_output=True)
    if probe.returncode == 0:
        pytest.skip("this Python has gi: the no-binding answer cannot be shown here")
    done = subprocess.run([sys.executable, "-I", str(app_capture.READER_SCRIPT)], input=b'{"op": "windows"}',
                          capture_output=True, timeout=30)
    assert done.returncode == 0 and json.loads(done.stdout)["error"] == "no_atspi"
