"""
DESK-16 on a real X server: a PRIVATE Xvfb with its own session and accessibility buses
(scripts/bench/desktop_bench_display.py, a11y=True); the owner's screen, keyboard, mouse and accessibility bus are
never touched. Skipped where Xvfb, a GTK 4 Python or at-spi2-registryd is missing.

The test project is a real GTK 4 app in tmp_path (form.py) with its unit test: the "Total due" label is styled with
the window's background colour (a CSS rule), the unit test passes. The coding side starts it with the verification's
launcher; the desktop side reads its window through the real AT-SPI reader and grabs ONE frame of its rectangle with
XGetImage (x11_image.py), in background mode: the defect is found, the item stays open; the fix makes it pass.
"""

from __future__ import annotations

import asyncio
import time

import pytest

from tests.support.script_folders import add_script_folders

add_script_folders("bench")

import desktop_bench_display as display_module  # noqa: E402
from engine.coding.verification import visual_handoff as vh  # noqa: E402
from engine.tools.desktop import visual_check as vc  # noqa: E402
from engine.tools.desktop import visual_run  # noqa: E402
from tests.unit.tools.desktop.test_visual_handoff import settings  # noqa: E402

pytestmark = pytest.mark.skipif(bool(display_module.missing()) or bool(display_module.a11y_missing()),
                                reason="no Xvfb / xdotool / GTK 4 Python / at-spi2-registryd here")

FORM = """
import sys
import gi
gi.require_version("Gtk", "4.0")
from gi.repository import Gtk, Gdk

TITLE = "DESK16 invoice form"
TOTAL_COLOUR = "{colour}"
CSS = "window, box {{ background: #ffffff; }} label.total {{ color: %s; font-size: 18px; }}" % TOTAL_COLOUR


def labels():
    return ["Total due", "Save"]


def build(app):
    provider = Gtk.CssProvider()
    provider.load_from_data(CSS.encode())
    Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), provider, 800)
    window = Gtk.ApplicationWindow(application=app, title=TITLE)
    window.set_default_size(420, 220)
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
    total = Gtk.Label(label=labels()[0])
    total.add_css_class("total")
    box.append(total)
    box.append(Gtk.Button(label=labels()[1]))
    window.set_child(box)
    window.present()


if __name__ == "__main__":
    app = Gtk.Application(application_id=None, flags=0)
    app.connect("activate", build)
    sys.exit(app.run([]))
"""
TEST = """
import ast, pathlib


def test_the_form_has_its_labels():
    tree = ast.parse(pathlib.Path(__file__).with_name("form.py").read_text())
    assert any(isinstance(node, ast.FunctionDef) and node.name == "labels" for node in tree.body)
"""
NOTES = """---
verification:
  visual:
    command: "{python} form.py"
    window: "DESK16 invoice"
    mode: background
    wait_s: 20
    checks:
      - readable: "Total due"
      - visible: "Save"
---
"""


@pytest.fixture
def screen(tmp_path):
    with display_module.PrivateDisplay(a11y=True) as display:
        yield display


def _project(tmp_path, colour: str):
    root = tmp_path / "form"
    root.mkdir(exist_ok=True)
    (root / "form.py").write_text(FORM.format(colour=colour), encoding="utf-8")
    (root / "test_form.py").write_text(TEST, encoding="utf-8")
    (root / "CarlEgid.md").write_text(NOTES.format(python=display_module.GTK_PYTHON), encoding="utf-8")
    return root


def test_the_desktop_agent_finds_what_the_tests_miss_on_a_real_window(tmp_path, screen):
    import os

    env = {key: value for key, value in screen.child_env().items() if key not in os.environ
           or os.environ[key] != value}
    rounds = []
    for colour in ("#ffffff", "#000000"):                  # the defect, then the fix
        root = _project(tmp_path, colour)
        handoff = vh.VisualHandoff(root, vh.declared(root), visual_run.port(settings(tmp_path),
                                                                           journal_folder=tmp_path / "journal"),
                                   env=env, log_dir=tmp_path / "logs")
        started = time.perf_counter()
        verdict = asyncio.run(handoff.run(True))
        rounds.append((colour, verdict, round((time.perf_counter() - started) * 1000)))
    (defect, first, first_ms), (fixed, second, second_ms) = rounds
    print(f"visual check with the app's start: defect {first_ms} ms {first.ms}, fixed {second_ms} ms {second.ms}")
    assert first.status == vc.DEFECTS, first.to_dict()
    [finding] = first.findings
    assert finding.element == "Total due" and finding.check == vc.READABLE and "1.00:1" in finding.description
    assert first.mode == vc.BACKGROUND and len(first.frames) == 1
    assert second.status == vc.PASSED and second.checked == 2, second.to_dict()
    assert not list((tmp_path / "form").glob("*.png"))     # frames never written
