"""
Background input on a captured window (engine/tools/desktop/background_input.py; agent.desktop_background_input with
agent.desktop_app_capture, A63-17), against a fake AT-SPI desktop, through the real permission step:

  - off: the refs of a captured window are for reading, refused without a dialog;
  - on: a click is the element's own action, typing is its text contents; the pointer and keyboard backends are never
    called and nothing is focused, so the user's front window is left alone (a program that raises itself is reported);
  - an element without an action, or a field without editable text, is refused instead of falling back to the pointer
    or the focus;
  - the existing approvals stay: the tool's dialog says "in the background", a Send click asks its explicit
    confirmation, a password needs the user's own value;
  - an element changed since the capture is refused; a stopped turn kills the reading program.
"""

from __future__ import annotations

import asyncio
import os
import sys

import pytest

from engine.security.permissions.permission_manager import ALLOW_ONCE, CONFIRM_DESTRUCTIVE, DENY
from engine.tools.desktop import accessibility, app_capture
from engine.tools.desktop import backends as desktop_backends
from tests.support.fake_atspi import FakeAtspi, mail_and_notes
from tests.unit.tools.desktop.test_app_capture import Harness


@pytest.fixture()
def desktop(monkeypatch):
    fake = mail_and_notes()

    async def reader(system=None):
        return app_capture.Reader(atspi=fake, where="the test")
    monkeypatch.setattr(app_capture, "reader", reader)
    monkeypatch.setattr(app_capture, "current_os", lambda: "linux")
    monkeypatch.setattr(app_capture, "image_backend", lambda *a, **k: ("", app_capture.WAYLAND_IMAGE))

    async def never(*args, **kwargs):                       # the pointer / keyboard backends must not be reached
        raise AssertionError("a foreground input backend was called")
    for name in ("click", "type_text", "press_keys"):
        monkeypatch.setattr(desktop_backends, name, never)
    accessibility._TREES.clear()
    return fake


@pytest.fixture()
def harness(services):
    services.settings.agent.desktop_app_capture = True
    services.settings.agent.desktop_background_input = True

    return lambda **options: Harness(services, **options)


def _refs(result) -> dict[str, str]:
    """{name: ref} of the elements listed in a capture."""
    refs = {}
    for line in result.output.splitlines():
        if line.startswith("[a") and '"' in line:
            refs[line.split('"')[1]] = line[1:line.index("]")]
    return refs


def test_off_the_refs_are_for_reading_only(services, harness, desktop):
    services.settings.agent.desktop_background_input = False
    h = harness()
    refs = _refs(h.call("take_screenshot", action="capture", app="notes"))
    refused = h.call("mouse_click", ref=refs["Sort"])
    assert not refused.ok and "agent.desktop_background_input" in refused.output and not h.requests
    assert not h.call("keyboard_type", ref="a1", text="eggs").ok and FakeAtspi.log == []


def test_click_and_type_act_through_the_element_never_the_pointer_or_the_focus(harness, desktop):
    h = harness()
    capture = h.call("take_screenshot", action="capture", app="notes")
    assert "act IN THE BACKGROUND" in capture.output
    refs = _refs(capture)
    clicked = h.call("mouse_click", ref=refs["Sort"])
    assert clicked.ok and "in the background" in clicked.output and "front window changed" not in clicked.output
    assert "your pointer, keyboard and front window are left alone" in h.requests[0].data["summary"]
    typed = h.call("keyboard_type", ref="a1", text="Milk, bread and eggs")
    assert typed.ok, typed.output
    assert FakeAtspi.log == [("action", "Sort", "click"), ("text", "", "Milk, bread and eggs")]
    assert not any(entry[0] == "focus" for entry in FakeAtspi.log)


def test_what_would_need_the_pointer_or_the_focus_is_refused(harness, desktop):
    h = harness()
    refs = _refs(h.call("take_screenshot", action="capture", app="Write: Hello - Mail"))
    no_action = h.call("mouse_click", ref=refs["Attach"])          # no AT-SPI action: a click by position
    assert not no_action.ok and "move your pointer" in no_action.output
    label = h.call("keyboard_type", ref=refs["Draft saved"], text="x")
    assert not label.ok and FakeAtspi.log == []


def test_the_existing_approvals_stay(harness, desktop, services):
    h = harness(answer=lambda event: DENY if event.data.get("destructive") else ALLOW_ONCE,
                user_text="the password is s3cret!")
    refs = _refs(h.call("take_screenshot", action="capture", app="Write: Hello - Mail"))
    services.permissions.set_full_access(h.conversation_id, True)
    refused = h.call("mouse_click", ref=refs["Send"])
    assert not refused.ok and "did NOT confirm" in refused.output and FakeAtspi.log == []
    h.answer = lambda event: CONFIRM_DESTRUCTIVE if event.data.get("destructive") else ALLOW_ONCE
    sent = h.call("mouse_click", ref=refs["Send"])
    assert sent.ok and "The user confirmed: send" in sent.output and ("action", "Send", "press") in FakeAtspi.log
    guessed = h.call("keyboard_type", ref=refs["Password"], text="guessed")
    assert not guessed.ok and "only when the user wrote" in guessed.output
    given = h.call("keyboard_type", ref=refs["Password"], text="s3cret!")
    assert given.ok and ("text", "Password", "s3cret!") in FakeAtspi.log
    assert "s3cret!" not in given.output


def test_a_changed_element_is_refused_and_a_raised_window_reported(harness, desktop):
    h = harness()
    refs = _refs(h.call("take_screenshot", action="capture", app="notes"))
    notes = desktop.desktop.children[1].children[0]
    notes.children[1].name = "Delete all"                          # the button changed since the capture
    changed = h.call("mouse_click", ref=refs["Sort"])
    assert not changed.ok and "changed since the capture" in changed.output and FakeAtspi.log == []
    notes.children[1].name = "Sort"
    original = desktop.Action.do_action

    def raises_itself(handle, index):                               # a program that brings its window forward
        desktop.desktop.children[0].children[0].states.discard("active")
        notes.states.add("active")
        return original(handle, index)
    desktop.Action.do_action = raises_itself
    raised = h.call("mouse_click", ref=refs["Sort"])
    assert raised.ok and "front window changed" in raised.output


def test_a_stopped_turn_kills_the_reading_program(tmp_path, monkeypatch):
    marker = tmp_path / "pid"
    script = tmp_path / "slow_reader.py"
    script.write_text(f"import os, time\nopen({str(marker)!r}, 'w').write(str(os.getpid()))\ntime.sleep(60)\n")
    monkeypatch.setattr(app_capture, "READER_SCRIPT", script)

    async def run():
        task = asyncio.create_task(app_capture.Reader(python=sys.executable).call({"op": "windows"}))
        for _ in range(200):
            await asyncio.sleep(0.05)
            if marker.exists() and marker.read_text():
                break
        task.cancel()                                               # the Stop button cancels the turn's tool call
        with pytest.raises(asyncio.CancelledError):
            await task
    asyncio.run(run())
    pid = int(marker.read_text())
    with pytest.raises(ProcessLookupError):
        os.kill(pid, 0)
