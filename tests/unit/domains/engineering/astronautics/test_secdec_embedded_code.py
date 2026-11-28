"""
Programs that run code carried in their input files, where no sandbox can isolate them (Windows, macOS): GMAT scripts
with Python / MATLAB calls and slicer profiles with post_process scripts are refused; every other run of GMAT, the
slicers, ASTAP and RIFE asks first, every time. With isolation (bubblewrap) nothing changes.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.security.guards import embedded_code


def _ctx(sandbox="task", ask=True, isolated=False, monkeypatch=None):
    if monkeypatch is not None:
        monkeypatch.setattr("engine.sandbox.core.detection.isolation_available", lambda agent=None: isolated)
    settings = SimpleNamespace(agent=SimpleNamespace(sandbox=sandbox), safety=SimpleNamespace(unsandboxed_programs_ask=ask))
    return SimpleNamespace(services=SimpleNamespace(settings=settings))


PYTHON_CALL = ("Create Spacecraft Sat;\nCreate Array out[1,1];\nBeginMissionSequence;\n"
               "[out] = Python.mymodule.compute(Sat.X);\n")


@pytest.mark.parametrize("text, found", [
    (PYTHON_CALL, ["CallPythonFunction"]),
    ("Create MatlabFunction Thrust;\nBeginMissionSequence;\n[a] = Thrust(b);\n", ["CallMatlabFunction"]),
    ("#Include 'other.script'\nBeginMissionSequence;\n", ["#Include"]),
    ("Create GmatFunction f;\nf.FunctionPath = 'f.gmf';\n", ["GmatFunction"]),
    ("Create Spacecraft Sat;\nBeginMissionSequence;\nPropagate Prop(Sat) {Sat.ElapsedDays = 1};\n", []),
    ("% [out] = Python.mymodule.compute(x);\nCreate Spacecraft Sat;\n", []),           # a comment
    ("Create ReportFile R;\nR.Filename = 'Python.results.txt';\n", []),               # inside a string
    ("Create Spacecraft MyPython;\nMyPython.X = 7000;\n", []),                          # a name, not the call
])
def test_gmat_code_calls(text, found):
    assert embedded_code.gmat_code_calls(text) == found


def test_slicer_post_process_ini_and_json(tmp_path):
    ini = tmp_path / "printer.ini"
    ini.write_text("layer_height = 0.2\npost_process = /usr/bin/python3 /home/u/fix.py\n")
    assert "fix.py" in embedded_code.slicer_post_process(ini)
    ini.write_text("layer_height = 0.2\npost_process = \n# post_process = evil\n")
    assert embedded_code.slicer_post_process(ini) == ""
    orca = tmp_path / "process.json"
    orca.write_text(json.dumps({"layer_height": "0.2", "post_process": ["C:\\tools\\fix.exe"]}))
    assert "fix.exe" in embedded_code.slicer_post_process(orca)
    orca.write_text(json.dumps({"layer_height": "0.2", "post_process": []}))
    assert embedded_code.slicer_post_process(orca) == ""
    broken = tmp_path / "broken.json"
    broken.write_text('{"post_process": ["run.sh"], ')
    assert "run.sh" in embedded_code.slicer_post_process(broken)
    assert embedded_code.slicer_post_process("") == ""
    assert embedded_code.slicer_post_process(tmp_path / "missing.ini") == ""


def test_refused_only_without_isolation(tmp_path, monkeypatch):
    profile = tmp_path / "p.ini"
    profile.write_text("post_process = script.sh\n")
    unisolated = _ctx(monkeypatch=monkeypatch, isolated=False)
    assert "isolated sandbox" in embedded_code.refusal_reason("gmat", unisolated, text=PYTHON_CALL)
    assert "post_process" in embedded_code.refusal_reason("slicer_profile", unisolated, path=profile)
    assert embedded_code.refusal_reason("gmat", unisolated, text="Create Spacecraft Sat;\n") == ""
    isolated = _ctx(monkeypatch=monkeypatch, isolated=True)
    assert embedded_code.refusal_reason("gmat", isolated, text=PYTHON_CALL) == ""
    assert embedded_code.refusal_reason("slicer_profile", isolated, path=profile) == ""
    # sandbox off: bubblewrap present but not used, so nothing isolates the program
    off = _ctx(sandbox="off", monkeypatch=monkeypatch, isolated=True)
    assert embedded_code.refusal_reason("gmat", off, text=PYTHON_CALL)


def test_must_ask_follows_isolation_and_setting(monkeypatch):
    assert embedded_code.must_ask(_ctx(monkeypatch=monkeypatch, isolated=False))
    assert not embedded_code.must_ask(_ctx(monkeypatch=monkeypatch, isolated=True))
    assert not embedded_code.must_ask(_ctx(ask=False, monkeypatch=monkeypatch, isolated=False))


def test_tools_ask_every_time_without_isolation(monkeypatch):
    from engine.domains.engineering.astronautics.tools import SpaceGmatTool
    from engine.domains.science.astronomy.tools import AstroPlateSolveTool
    from engine.domains.engineering.fabrication.tools import FabSliceTool
    from engine.domains.arts.film.tools import FilmProcessTool

    rife = {"action": "slow_motion", "method": "rife", "path": "a.mp4"}
    for isolated in (False, True):
        context = _ctx(monkeypatch=monkeypatch, isolated=isolated)
        for tool, arguments in ((SpaceGmatTool(), {"path": "m.script"}), (FabSliceTool(), {"path": "a.stl"}),
                                (AstroPlateSolveTool(), {"path": "sky.fits"}), (FilmProcessTool(), rife)):
            assert tool.always_confirm(arguments, context) is (not isolated), tool.name
            assert tool.requires_confirmation(arguments, context) is (not isolated), tool.name
        # ffmpeg slow motion and other film actions: unchanged
        assert not FilmProcessTool().always_confirm({"action": "slow_motion", "method": "interpolate"}, context)
        assert not FilmProcessTool().always_confirm({"action": "proxy"}, context)


def test_gmat_tool_refuses_python_calls_without_isolation(tmp_path, monkeypatch):
    from engine.domains.framework import dependencies
    from engine.sandbox import core as sandbox
    from engine.domains.engineering.astronautics.tools import SpaceGmatTool

    program = tmp_path / "gmat" / "bin" / "GmatConsole"
    program.parent.mkdir(parents=True)
    program.write_text("#!/bin/sh\n")
    dependencies.clear_cache()
    monkeypatch.setattr(dependencies, "_program", lambda target: str(program))
    monkeypatch.setattr(dependencies, "require", lambda agent, keys, settings: "")
    monkeypatch.setattr(dependencies, "check", lambda deps, settings: [SimpleNamespace(found=str(program))])
    ran = []

    async def fake_run(plan, command, cwd, timeout_s, **kwargs):
        ran.append(command)
        return SimpleNamespace(code=0, output="done", exit_reason="", note=lambda: "")

    monkeypatch.setattr(sandbox.runner, "run_sandboxed", fake_run)
    monkeypatch.setattr(sandbox.plan, "plan_for", lambda context, **kwargs: SimpleNamespace(isolated=False, network=False))
    script = tmp_path / "m.script"
    script.write_text(PYTHON_CALL)
    workspace = tmp_path / "ws"
    workspace.mkdir()
    context = _ctx(monkeypatch=monkeypatch, isolated=False)
    context.workspace = workspace
    context.code_root = tmp_path
    context.project_root = None

    async def status(text):
        return None

    context.status = status
    monkeypatch.setattr("engine.coding.workspace.paths.resolve_code_path", lambda raw, ctx: Path(raw))
    monkeypatch.setattr("engine.domains.engineering.astronautics.tools.common._settings", lambda services: SimpleNamespace(gmat_timeout_s=5))
    try:
        refused = asyncio.run(SpaceGmatTool().run({"path": str(script)}, context))
        assert not refused.ok and "CallPythonFunction" in refused.output and not ran
        assert not (workspace / "outputs" / "m_run.script").exists()            # nothing written before the refusal
        script.write_text("Create Spacecraft Sat;\nBeginMissionSequence;\n")
        accepted = asyncio.run(SpaceGmatTool().run({"path": str(script)}, context))
        assert accepted.ok and ran
    finally:
        dependencies.clear_cache()


def test_slicer_refuses_post_process_profile_without_isolation(tmp_path, monkeypatch):
    from engine.domains.engineering.fabrication.tools import FabSliceTool

    stl = tmp_path / "cube.stl"
    stl.write_text("solid x\nendsolid x\n")
    profile = tmp_path / "printer.ini"
    profile.write_text("post_process = /home/u/upload.sh\n")
    monkeypatch.setattr("engine.formats.mesh3d.programs.find_slicer", lambda configured="": ("prusa", "/usr/bin/prusa-slicer"))
    ran = []

    async def fake_sandboxed(*args, **kwargs):
        ran.append(args)
        return SimpleNamespace(code=1, output="slicer stub")

    monkeypatch.setattr("engine.domains.engineering.fabrication.tools.common._sandboxed", fake_sandboxed)
    context = _ctx(monkeypatch=monkeypatch, isolated=False)
    context.services.settings.model3d = SimpleNamespace(slicer="", slicer_config="", slicer_timeout_s=5)
    context.workspace = tmp_path / "ws"
    context.workspace.mkdir()
    context.code_root = tmp_path
    context.project_root = None

    async def status(text):
        return None

    context.status = status
    refused = asyncio.run(FabSliceTool().run({"path": str(stl), "profile": str(profile)}, context))
    assert not refused.ok and "post_process" in refused.output and not ran
    # the configured default profile is checked too
    context.services.settings.model3d.slicer_config = str(profile)
    refused = asyncio.run(FabSliceTool().run({"path": str(stl)}, context))
    assert not refused.ok and "post_process" in refused.output and not ran
    # with isolation the slicer runs (here: the stub fails, but it was started)
    isolated = _ctx(monkeypatch=monkeypatch, isolated=True)
    context.services.settings.agent = isolated.services.settings.agent
    asyncio.run(FabSliceTool().run({"path": str(stl), "profile": str(profile)}, context))
    assert ran
