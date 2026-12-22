"""
The capability inventory, the doctor and the demo that needs nothing (engine/tools/desktop/capabilities.py, demo.py,
DESK-01): on a clean computer (no display, no tools, no AT-SPI, no OCR) every missing capability says how to enable
it or why it cannot be; Linux X11 is checked in full; GNOME on Wayland says what it cannot do (no click-through
overlay: DESK-D1; no input origin, so no direct control: DESK-D2); other systems are "not verified", never claimed;
the demo runs with no display, microphone, capture, network or model, sends nothing in guide and simulation and types
in the background through the element's text, never clicking Send without the owner.
"""

from __future__ import annotations

import asyncio
import json
import sys
from types import SimpleNamespace

import pytest

from engine.tools.desktop import capabilities, demo
from tests.support.desktop_platform import fake_platform

SETTINGS = SimpleNamespace(desktop_agent=SimpleNamespace(enabled=False, gate_existing_tools=False,
                                                         direct_control=False),
                           ollama=SimpleNamespace(default_model="qwen3.5:4b", vision_model="qwen3.5:4b"),
                           speech=SimpleNamespace(stt_model="small", wake_word_model=""))


def lines(env, which=lambda name: None, atspi="", xinput2=False, languages=(), settings=SETTINGS):
    found = capabilities.inventory(settings, env, which, atspi_where=lambda: atspi, xinput2=lambda: xinput2,
                                   tesseract_languages=lambda: list(languages))
    return {line.id: line for line in found}


@pytest.fixture(autouse=True)
def linux(monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")


def test_a_clean_computer_says_how_to_enable_every_missing_capability():
    found = lines({})
    missing = [line for line in found.values() if line.status in (capabilities.UNAVAILABLE, capabilities.OFF)]
    assert missing and all(line.fix or line.detail for line in missing)
    assert found["session"].status == capabilities.UNAVAILABLE and "graphical session" in found["session"].fix
    assert "gir1.2-atspi-2.0" in found["input.atspi"].fix
    assert "tesseract" in found["targets.ocr"].fix
    assert found["mode.guide"].status == found["mode.simulation"].status == capabilities.AVAILABLE
    assert found["mode.background"].status == capabilities.UNAVAILABLE
    assert found["mode.direct"].status == capabilities.OFF and "direct_control" in found["mode.direct"].fix
    assert found["switch.enabled"].status == capabilities.OFF


def test_linux_x11_with_everything_is_checked_line_by_line():
    tools = {"xdotool", "import", "tesseract"}
    on = SimpleNamespace(**{**SETTINGS.__dict__, "desktop_agent": SimpleNamespace(
        enabled=True, gate_existing_tools=True, direct_control=True)})
    found = lines({"DISPLAY": ":0", "XDG_CURRENT_DESKTOP": "XFCE"}, lambda name: name in tools and f"/usr/bin/{name}",
                  atspi="this computer's Python (/usr/bin/python3)", xinput2=True, languages=["eng", "ita", "osd"],
                  settings=on)
    for name in ("session", "capture.one_window", "input.xdotool", "input.atspi", "targets.atspi", "targets.ocr",
                 "input.origin", "mode.background", "mode.direct", "switch.enabled"):
        assert found[name].status == capabilities.AVAILABLE, name
    assert found["targets.ocr"].detail == "languages: eng, ita"
    assert found["targets.dom"].status == found["overlay"].status == capabilities.NOT_VERIFIED   # never claimed
    assert "ydotool" not in str(found)                                                         # not a Wayland line


def test_gnome_on_wayland_says_what_it_cannot_do():
    found = lines({"WAYLAND_DISPLAY": "wayland-0", "DISPLAY": ":0", "XDG_CURRENT_DESKTOP": "ubuntu:GNOME"},
                  lambda name: name in ("xdotool", "tesseract") and name, atspi="the engine's Python", xinput2=True)
    assert found["overlay"].status == capabilities.UNAVAILABLE and "DESK-D1" in found["overlay"].fix
    assert found["input.origin"].status == capabilities.UNAVAILABLE and "DESK-D2" in found["input.origin"].fix
    assert "XWayland windows only" in found["input.xdotool"].detail
    assert found["input.ydotool"].status == capabilities.UNAVAILABLE and "ydotoold" in found["input.ydotool"].fix
    assert found["capture.portal"].status == capabilities.NOT_VERIFIED
    on = SimpleNamespace(**{**SETTINGS.__dict__, "desktop_agent": SimpleNamespace(
        enabled=True, gate_existing_tools=False, direct_control=True)})
    direct = lines({"WAYLAND_DISPLAY": "wayland-0", "XDG_CURRENT_DESKTOP": "GNOME"}, settings=on)["mode.direct"]
    assert direct.status == capabilities.UNAVAILABLE and "Wayland" in direct.detail


@pytest.mark.parametrize("system", ["windows", "macos"])
def test_other_systems_are_not_verified(monkeypatch, system):
    """The platform line, then the matrix of that system's adapter (DESK-15): nothing is ever available there."""
    monkeypatch.setattr(sys, "platform", "darwin" if system == "macos" else "win32")
    with fake_platform(system):
        found = capabilities.inventory(SETTINGS, {}, lambda name: None, atspi_where=lambda: "")
    assert found[0].id == "platform" and found[0].status == capabilities.NOT_VERIFIED
    assert [line.group for line in found[1:]] == ["platform"] * 9
    assert {line.status for line in found[1:]} <= {capabilities.NOT_VERIFIED, capabilities.UNAVAILABLE}


def test_the_doctor_report_and_its_text():
    report = capabilities.doctor(SETTINGS, {}, which=lambda name: None, atspi_where=lambda: "",
                                 xinput2=lambda: False, tesseract_languages=lambda: [])
    assert report["session"] == "none" and report["demo"] == capabilities.DEMO
    assert sum(report["counts"].values()) == len(report["lines"]) and json.dumps(report)
    text = capabilities.render(report)
    assert "->" in text and capabilities.DEMO in text


def test_the_demo_needs_nothing_and_sends_nothing_in_guide_and_simulation(monkeypatch):
    for name in ("DISPLAY", "WAYLAND_DISPLAY", "DBUS_SESSION_BUS_ADDRESS"):
        monkeypatch.delenv(name, raising=False)
    report = asyncio.run(demo.run_demo())
    sessions = {session["mode"]: session for session in report["sessions"]}
    assert sessions["guide"]["inputs_to_the_app"] == sessions["simulation"]["inputs_to_the_app"] == 0
    assert [step["status"] for step in sessions["guide"]["steps"]] == ["guided"]
    assert [step["status"] for step in sessions["simulation"]["steps"]] == ["simulated", "simulated"]
    assert sessions["simulation"]["steps"][1]["verdict"] == "confirm"
    background = sessions["background"]["steps"]
    assert background[0]["status"] == "done" and background[0]["verified"] == "the text was read back"
    assert background[1]["status"] == "needs_confirmation"
    assert report["app"] == {"search": "invoice", "sent": 0, "deleted": 0}
    assert "Background" in demo.render(report)
