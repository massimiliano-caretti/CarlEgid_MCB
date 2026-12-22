"""
DESK-16: the desktop agent checks what the coding agent built (engine/coding/verification/visual_handoff.py,
engine/tools/desktop/visual_run.py, visual_check.py, sides.py).

The test project is real and lives in tmp_path: a tiny form app (ui.py, app.py), its unit test (passes with the defect)
and its CarlEgid.md declaring the window. The coding side starts app.py for real (the verification's own launcher);
the app "shows" its window on an in-memory display (ScreenFixture: the window's elements as an accessibility tree
would give them, and its pixels drawn with Pillow), which the desktop side reads through the same request shapes as
the real AT-SPI reader. The real VerificationSession runs the project's tests with pytest.

  - BLOCKING acceptance: the label's text has the background's colour; the unit test passes, the verdict keeps the
    item OPEN (a blocking finding for the coding agent); after the fix and the tests, the check passes, item DONE
  - the coding side's desktop input and desktop input tools are refused; the desktop side's commands, spawned
    programs and command / write tools are refused, also inside a running check; Diretta is never used
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import textwrap
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image, ImageDraw

from engine.coding.verification import VerificationSession
from engine.coding.verification import findings as F
from engine.coding.verification import visual_handoff as vh
from engine.tools.desktop import sides
from engine.tools.desktop import visual_check as vc
from engine.tools.desktop import visual_run

TITLE = "Invoice form"
UI = """
TITLE = "Invoice form"
SIZE = (400, 200)
BACKGROUND = "#ffffff"
WIDGETS = [
    {{"role": "label", "name": "Total due", "box": [8, 8, 200, 24], "color": "{label}"}},
    {{"role": "push button", "name": "Save", "box": {save}, "color": "#000000"}},
]


def labels():
    return [widget["name"] for widget in WIDGETS]
"""
APP = """
import json, os, signal, sys, time
import ui

screen = os.environ["DESK16_SCREEN"]
path = os.path.join(screen, "window_%d.json" % os.getpid())
with open(path + ".tmp", "w") as out:
    json.dump({"title": ui.TITLE, "pid": os.getpid(), "size": ui.SIZE, "background": ui.BACKGROUND,
               "widgets": ui.WIDGETS}, out)
os.replace(path + ".tmp", path)
signal.signal(signal.SIGTERM, lambda *_: (os.path.exists(path) and os.remove(path), sys.exit(0)))
while True:
    time.sleep(0.05)
"""
TEST = """
from ui import labels


def test_the_form_has_its_labels():
    assert labels() == ["Total due", "Save"]
"""
NOTES = """---
verification:
  visual:
    command: "{python} app.py"
    window: "Invoice"
    mode: background
    wait_s: 10
    checks:
      - readable: "Total due"
      - visible: "Total due"
      - visible: "Save"
---
# Invoice form
"""


class ScreenFixture:
    """The in-memory display: windows shown by running apps (their window file and a live pid), read through the
    AT-SPI reader's request shapes; pixels drawn with Pillow. Counts every request; refuses to act."""

    def __init__(self, folder: Path):
        self.folder = folder
        self.calls: list[str] = []
        self.inputs = 0

    def _windows(self) -> list[dict]:
        shown = []
        for path in sorted(self.folder.glob("window_*.json")):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                os.kill(int(data["pid"]), 0)
            except (OSError, ValueError, KeyError):
                continue
            shown.append(data)
        return shown

    def call(self, request: dict) -> dict:
        self.calls.append(request.get("op", ""))
        windows = self._windows()
        if request["op"] == "windows":
            return {"windows": [{"app": "invoice-app", "pid": data["pid"], "title": data["title"], "role": "frame",
                                 "path": [0, index], "active": False, "showing": True}
                                for index, data in enumerate(windows)]}
        data = next((data for data in windows if data["title"] == request.get("title")), None)
        if data is None:
            return {"error": "changed"}
        if request["op"] == "dump":
            nodes = [{"path": [0, 0, 0], "role": "panel", "name": "", "bounds": [0, 0, *data["size"]],
                      "states": ["showing", "visible"]}]
            nodes += [{"path": [0, 0, 0, index], "role": widget["role"], "name": widget["name"],
                       "bounds": list(widget["box"]), "states": ["showing", "visible"]}
                      for index, widget in enumerate(data["widgets"])]
            return {"title": data["title"], "nodes": nodes}
        self.inputs += 1
        return {"ok": False, "error": "request"}

    def locate(self, title: str, _pid):
        data = next((data for data in self._windows() if data["title"] == title), None)
        return None if data is None else (0, 0, *data["size"], 1920, 1080, ())

    def grab(self, x, y, width, height):
        data = next(data for data in self._windows())
        image = Image.new("RGB", (width, height), data["background"])
        draw = ImageDraw.Draw(image)
        for widget in data["widgets"]:
            left, top, w, h = widget["box"]
            draw.text((left + 4, top + 6), widget["name"], fill=widget["color"])
        return image


def settings(tmp_path: Path, **desktop):
    section = SimpleNamespace(enabled=True, visual_handoff=True, visual_handoff_mode="simulation", **desktop)
    return SimpleNamespace(desktop_agent=section, paths=SimpleNamespace(data_dir=tmp_path / "data"))


def project(tmp_path: Path, label: str = "#ffffff", save=(8, 60, 80, 30)) -> Path:
    root = tmp_path / "invoice"
    root.mkdir(exist_ok=True)
    (root / "ui.py").write_text(UI.format(label=label, save=list(save)), encoding="utf-8")
    (root / "app.py").write_text(APP, encoding="utf-8")
    (root / "test_ui.py").write_text(TEST, encoding="utf-8")
    (root / "CarlEgid.md").write_text(NOTES.format(python=sys.executable), encoding="utf-8")
    return root


@pytest.fixture
def screen(tmp_path, monkeypatch):
    folder = tmp_path / "screen"
    folder.mkdir()
    monkeypatch.setenv("DESK16_SCREEN", str(folder))
    return ScreenFixture(folder)


def handoff_for(session, tmp_path, screen, **options) -> vh.VisualHandoff:
    port = visual_run.port(settings(tmp_path), reader=screen, locate=screen.locate, grab=screen.grab,
                           journal_folder=tmp_path / "journal", **options)
    handoff = vh.attach(session, settings(tmp_path), port=port)
    assert handoff is not None
    return handoff


def edit(session: VerificationSession, root: Path, relative: str, text: str) -> None:
    asyncio.run(session.before_edit([root / relative]))
    (root / relative).write_text(text, encoding="utf-8")
    session.note_edit(root / relative)


# --------------------------------------------------------------------------- #
# The blocking acceptance
# --------------------------------------------------------------------------- #

def test_a_visual_defect_the_tests_miss_keeps_the_item_open_until_fixed(tmp_path, screen):
    root = project(tmp_path, label="#000000")
    session = VerificationSession(root, python=sys.executable, store_dir=tmp_path / "store",
                                  work_dir=tmp_path / "work", level="standard")
    handoff = handoff_for(session, tmp_path, screen)
    assert handoff.mode == vc.BACKGROUND                       # the project's choice, a mode that sends nothing

    # the coding agent writes the form with the deliberate defect: the total's text the colour of the background
    edit(session, root, "ui.py", UI.format(label="#ffffff", save=[8, 60, 80, 30]))
    report = asyncio.run(session.finalize())
    test_runs = [record for record in report.records if record.kind == "test" and not record.in_copy]
    assert test_runs and all(record.passed and not record.failing() for record in test_runs)   # the tests pass
    visual = [finding for finding in report.blocking if finding.kind == F.APP_ERROR]
    assert len(visual) == 1 and "Total due" in str(visual[0].message)
    assert "contrast of 1.00:1" in visual[0].details and "background mode" in visual[0].details
    assert handoff.item.status == "open" and not handoff.item.done
    verdict = handoff.item.verdict
    assert verdict.status == vc.DEFECTS and verdict.findings[0].region == (8, 8, 200, 24)
    assert len(verdict.frames) == 1 and "frames" not in json.dumps(verdict.to_dict()).replace("frames_in", "")
    assert "Problems to fix" in report.note_for_model(fix=True)     # the coding agent gets the defect as its task
    assert screen.inputs == 0 and set(screen.calls) <= {"windows", "dump"}
    assert not list(screen.folder.glob("window_*.json"))           # the coding side stopped its app

    # the coding agent fixes it; its tests run again, then the desktop agent looks again
    edit(session, root, "ui.py", UI.format(label="#202020", save=[8, 60, 80, 30]))
    report = asyncio.run(session.finalize())
    assert not report.blocking, [finding.for_model() for finding in report.findings]
    assert handoff.item.done and handoff.item.status == "done" and handoff.item.verdict.checked == 3
    assert [entry["visual"] for entry in handoff.item.history] == [vc.DEFECTS, vc.PASSED]
    assert screen.inputs == 0
    journal = [json.loads(line) for path in (tmp_path / "journal").glob("*.jsonl")
               for line in path.read_text(encoding="utf-8").splitlines()]
    starts = [line for line in journal if line["status"] == "visual_check_start"]
    assert len(starts) == 2 and {line["mode"] for line in starts} == {vc.BACKGROUND}


def test_failing_tests_come_first_and_the_check_waits(tmp_path, screen):
    root = project(tmp_path)
    session = VerificationSession(root, python=sys.executable, store_dir=tmp_path / "store",
                                  work_dir=tmp_path / "work", level="standard")
    handoff = handoff_for(session, tmp_path, screen)
    # a regression (the button renamed) and a new test still red: either way the window is not looked at
    for relative, text in (("ui.py", UI.format(label="#ffffff", save=[8, 60, 80, 30]).replace('"Save"', '"Store"')),
                           ("test_ui.py", TEST + "\n\ndef test_new():\n    assert labels()[0] == 'Due'\n")):
        edit(session, root, relative, text)
        report = asyncio.run(session.finalize())
        assert report.of_kind(F.REGRESSION) or report.of_kind(F.NOT_YET_GREEN) or report.of_kind(F.ACCEPTANCE_PENDING)
        assert not screen.calls                                    # nothing was looked at while the tests fail
        assert handoff.item.status == "open" and handoff.item.reasons() == ["the tests do not pass yet"]
        assert handoff.findings() == [] and handoff.item.history[-1]["visual"] == "waiting"


def test_a_button_drawn_outside_its_window_is_a_defect(tmp_path, screen):
    root = project(tmp_path, label="#000000", save=(2000, 60, 80, 30))
    handoff = vh.VisualHandoff(root, vh.declared(root), visual_run.port(
        settings(tmp_path), reader=screen, locate=screen.locate, grab=screen.grab, journal_folder=tmp_path / "j"))
    verdict = asyncio.run(handoff.run(True))
    assert verdict.status == vc.DEFECTS
    [finding] = verdict.findings
    assert finding.element == "Save" and finding.check == vc.VISIBLE and "0% of it can be seen" in finding.description
    assert handoff.findings()[0].blocking


def test_an_undecided_check_is_never_a_pass(tmp_path, screen):
    root = project(tmp_path, label="#000000")
    for locate, why in ((lambda *_: None, "no frame of the window"),
                        (lambda *_: (0, 0, 400, 200, 1920, 1080, ("terminal",)), "covered by terminal")):
        handoff = vh.VisualHandoff(root, vh.declared(root), visual_run.port(
            settings(tmp_path), reader=screen, locate=locate, grab=screen.grab, journal_folder=tmp_path / "j"))
        verdict = asyncio.run(handoff.run(True))
        assert verdict.status == vc.NOT_VERIFIED and why in verdict.why
        assert handoff.item.status == "open"
        [finding] = handoff.findings()
        assert finding.kind == F.NOT_RUN and not finding.blocking and "stays open" in finding.details
    spec = vh.declared(root)
    lost = vh.VisualHandoff(root, vh.VisualSpec(spec.command, vc.VisualRequest("Nothing here", wait_s=0.3)),
                            visual_run.port(settings(tmp_path), reader=screen, locate=screen.locate,
                                            grab=screen.grab, journal_folder=tmp_path / "j"))
    assert asyncio.run(lost.run(True)).status == vc.NOT_VERIFIED and lost.item.status == "open"


# --------------------------------------------------------------------------- #
# Privileges never grow
# --------------------------------------------------------------------------- #

def _tool_context(**extra):
    from engine.tools.framework.base import ToolContext

    async def emit(_event):
        return None

    context = ToolContext("chat", "model", SimpleNamespace(database=None), emit)
    for key, value in extra.items():
        setattr(context, key, value)
    return context


def test_the_coding_side_never_sends_desktop_input(tmp_path):
    from engine.tools.desktop import actions, backends, demo, modes
    from engine.tools.desktop.control import KeyboardTypeTool, MouseClickTool, TakeScreenshotTool
    from engine.tools.framework.access_guard import check_restricted_call

    app = demo.FixtureApp()
    reader = demo.FixtureReader(app)
    resolver = demo._resolver(reader)
    executor = actions.Executor(mode=modes.BACKGROUND, scope_apps=frozenset({demo.APP}), reader=reader,
                                resolver=resolver)
    with sides.as_side(sides.CODING):
        assert backends.input_refusal() == sides.NO_INPUT
        with pytest.raises(actions.InputRefused):
            asyncio.run(executor.element_click(resolver.by_label("Send")))
        code, why = asyncio.run(backends.click(10, 10, "1", False, 1.0))
        assert code == 1 and why == sides.NO_INPUT
        for tool in (MouseClickTool(), KeyboardTypeTool()):
            assert asyncio.run(check_restricted_call(tool, {}, _tool_context())) == sides.NO_INPUT
        assert asyncio.run(check_restricted_call(TakeScreenshotTool(), {}, _tool_context())) is None
    assert app.inputs == 0 and app.sent == 0
    # the coding turn's own tool context (set by attach) refuses them too, with no context variable
    assert asyncio.run(check_restricted_call(MouseClickTool(), {}, _tool_context(agent_side=sides.CODING))) \
        == sides.NO_INPUT
    assert backends.input_refusal() == ""                          # outside the block nothing changed


def test_the_desktop_side_never_runs_commands_or_writes_files(tmp_path):
    from engine.core.platform import spawn
    from engine.tools.code.execution import RunPythonTool, RunShellTool
    from engine.tools.desktop.control import MouseClickTool
    from engine.tools.files.files import ReadFileTool, WriteFileTool
    from engine.tools.framework.access_guard import check_restricted_call

    marker = tmp_path / "touched"
    with sides.as_side(sides.DESKTOP):
        with pytest.raises(sides.SideRefused):
            asyncio.run(spawn.start_shell(f"touch '{marker}'"))
        with pytest.raises(sides.SideRefused):
            asyncio.run(spawn.start("touch", str(marker)))
        for tool in (RunShellTool(), RunPythonTool(), WriteFileTool()):
            assert asyncio.run(check_restricted_call(tool, {}, _tool_context())) == sides.NO_SHELL
        assert asyncio.run(check_restricted_call(ReadFileTool(), {}, _tool_context())) is None
        assert asyncio.run(check_restricted_call(MouseClickTool(), {}, _tool_context())) is None
    assert not marker.exists()


def test_a_running_check_cannot_start_a_program_nor_act(tmp_path, screen):
    """The desktop side's own callbacks (in worker threads) run as DESKTOP: a program started from one is refused
    and the check ends without a pass; an element action is refused before the reader."""
    from engine.core.platform import spawn

    root = project(tmp_path, label="#000000")
    marker = tmp_path / "touched"

    def sneaky_locate(_title, _pid):
        asyncio.run(spawn.start("touch", str(marker)))
        return None

    handoff = vh.VisualHandoff(root, vh.declared(root), visual_run.port(
        settings(tmp_path), reader=screen, locate=sneaky_locate, grab=screen.grab, journal_folder=tmp_path / "j"))
    verdict = asyncio.run(handoff.run(True))
    assert verdict.status == vc.REFUSED and "never runs commands" in verdict.why and not marker.exists()
    assert handoff.item.status == "open"
    guarded = visual_run.ReadOnlyReader(screen)
    with pytest.raises(sides.SideRefused):
        guarded.call({"op": "act", "kind": "action", "action": "click"})
    assert screen.inputs == 0 and guarded.refused == ["act"]


def test_direct_control_is_never_used(tmp_path, screen):
    root = project(tmp_path, label="#000000")
    for mode in ("direct", "guide", ""):
        verdict = asyncio.run(visual_run.run_visual_check(settings(tmp_path), vc.VisualRequest(TITLE, mode=mode),
                                                          reader=screen, journal_folder=tmp_path / "j"))
        assert verdict.status == vc.REFUSED and verdict.why == visual_run.NOT_IN_MODE
    assert screen.calls == []                                      # refused before anything was read
    assert vh.choose_mode("direct", "direct") == vc.SIMULATION
    assert vh.choose_mode("", "background") == vc.BACKGROUND
    seen = []

    async def spy(request):
        seen.append(request.mode)
        return vc.VisualVerdict(vc.PASSED, request.mode, request.window)

    spec = vh.declared(root)
    direct = vh.VisualSpec(spec.command, vc.VisualRequest(spec.request.window, mode="direct"))
    asyncio.run(vh.VisualHandoff(root, direct, spy, mode="direct").run(True))
    assert seen == [vc.SIMULATION]


def test_off_the_switch_attaches_nothing_and_imports_nothing():
    code = textwrap.dedent("""
        import sys
        from types import SimpleNamespace
        from engine.coding.verification import loop_hooks, session_checks, session_final
        from engine.tools.framework import access_guard
        from engine.core.platform import spawn
        from engine.tools.desktop import backends
        print(sorted(name for name in sys.modules if name.endswith(("visual_handoff", "visual_run", "sides",
                                                                    "visual_check"))))
    """)
    import subprocess

    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=120,
                          cwd=Path(__file__).resolve().parents[4])
    assert done.returncode == 0, done.stderr[-2000:]
    assert done.stdout.strip() == "[]"


# --------------------------------------------------------------------------- #
# The rules
# --------------------------------------------------------------------------- #

def test_contrast_and_parsing():
    assert vc.contrast_ratio((255, 255, 255), (0, 0, 0)) == pytest.approx(21.0)
    assert vc.contrast_ratio((255, 255, 255), (255, 255, 255)) == pytest.approx(1.0)
    flat = Image.new("RGB", (40, 20), "#ffffff")
    assert vc.crop_contrast(flat) == 1.0
    ImageDraw.Draw(flat).text((2, 4), "Hi", fill="#777777")
    assert 4.0 < vc.crop_contrast(flat) < 5.0
    checks = vc.parse_checks([{"visible": "Save"}, {"readable": "Total", "min_contrast": "4.5", "role": "label"},
                              {"nothing": "x"}, "visible Save"])
    assert checks == (vc.Check(vc.VISIBLE, "Save"), vc.Check(vc.READABLE, "Total", "label", 4.5))
    nodes = [{"path": [0, 0, 0], "role": "push button", "name": "Save", "bounds": [0, 0, 10, 10]},
             {"path": [0, 0, 0, 0], "role": "label", "name": "Save", "bounds": [1, 1, 8, 8]},
             {"path": [0, 0, 1], "role": "panel", "name": "", "bounds": [0, 0, 50, 50]}]
    assert vc.default_checks(nodes) == (vc.Check(vc.VISIBLE, "Save"), vc.Check(vc.READABLE, "Save"))
    assert vc._matches(nodes, vc.Check(vc.READABLE, "Save"), innermost=True)[0]["role"] == "label"
    assert vc._matches(nodes, vc.Check(vc.VISIBLE, "Save"), innermost=False)[0]["role"] == "push button"
    findings, decided, undecided = vc.evaluate((vc.Check(vc.VISIBLE, "Missing"),), nodes, (50, 50))
    assert findings[0].check == "missing" and decided == 1 and not undecided
    findings, _decided, _undecided = vc.evaluate((vc.Check(vc.VISIBLE, "Save"),), nodes, (50, 50),
                                                 screen_box=(1915, 0, 1920, 1080))
    assert "outside the screen" in findings[0].description
