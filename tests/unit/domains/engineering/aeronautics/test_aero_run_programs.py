"""
L5.3c: aero_run (engine/domains/engineering/aeronautics/tools/run.py) with every program faked at the process
boundary: XFOIL from an airfoil file and its failures, AVL from a .avl file (only AFILE neighbours copied) or from
surfaces, JSBSim scripts (files produced, end time, failures), the unknown / missing program and missing path
answers, the process wrapper's timeout / start errors and the sandbox prefix (network off, run folder writable).
"""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.domains.engineering.aeronautics import AeroError
from engine.domains.engineering.aeronautics import tools as aeronautics_tools
from tests.unit.domains.engineering.aeronautics.test_aeronautics_agent import _context, _run
from tests.unit.domains.engineering.aeronautics.test_aeronautics_engine import xfoil_polar_text

run_module = aeronautics_tools.run

AVL_FORCES = """ Vortex Lattice Output -- Total Forces
  Alpha =   4.00000     pb/2V =   0.00000     p'b/2V =   0.00000
  Mach  =   0.000
  CLtot =   0.48210     CDtot =   0.01250
  CDind =   0.00950     e =   0.9712
  Cmtot =  -0.05100
"""
AVL_STABILITY = " CLa =   5.1020    Cma =  -1.2000\n Cnb =   0.0610    Clb =  -0.0400\n Neutral point  Xnp =   0.3110\n"


@pytest.fixture
def fake_programs(monkeypatch):
    """Every program "installed" at /opt/fake/<name>; `writes` decides what each fake run leaves in its folder."""
    from engine.domains.framework import dependencies

    dependencies.clear_cache()
    monkeypatch.setattr(dependencies, "_program", lambda target: f"/opt/fake/{target.split('|')[0]}")
    monkeypatch.setattr(dependencies, "_agent_env_program", lambda python, target: "")
    monkeypatch.setattr(run_module, "_prefix", lambda *args: None)
    state = SimpleNamespace(calls=[], writes={}, code=0, stdout="", stderr="")

    def fake_run(command, prefix, stdin, cwd, timeout_s):
        state.calls.append({"command": command, "stdin": stdin, "cwd": cwd})
        for name, text in state.writes.items():
            (cwd / name).write_text(text, encoding="utf-8")
        return SimpleNamespace(returncode=state.code, stdout=state.stdout, stderr=state.stderr)

    monkeypatch.setattr(run_module, "_run", fake_run)
    yield state
    dependencies.clear_cache()


# --------------------------------------------------------------------------- #
# XFOIL
# --------------------------------------------------------------------------- #

def test_xfoil_from_an_airfoil_file(services, tmp_path, fake_programs):
    from engine.domains.engineering.aeronautics.airfoils import naca_coordinates, write_dat

    dat = tmp_path / "foil.dat"
    dat.write_text(write_dat("file foil", naca_coordinates("0012", 31)), encoding="utf-8")
    fake_programs.writes = {"polar.txt": xfoil_polar_text()}
    result = _run(aeronautics_tools.AeroRunTool(), {"program": "XFOIL", "path": str(dat), "args": {}},
                  _context(services))
    assert result.ok, result.output
    call = fake_programs.calls[0]
    assert "LOAD airfoil.dat" in call["stdin"] and "VISC 1e+06" in call["stdin"]
    assert (call["cwd"] / "airfoil.dat").read_text().startswith("file foil")
    assert dat.read_text().startswith("file foil")                              # the input is only read
    assert any(f.name == "polar.txt" for f in result.files)


def test_xfoil_without_a_polar_or_with_few_points(services, fake_programs):
    fake_programs.stderr = "VISCAL:  Convergence failed"
    failed = _run(aeronautics_tools.AeroRunTool(), {"program": "xfoil", "args": {"naca": "2412"}}, _context(services))
    assert not failed.ok and "XFOIL wrote no polar" in failed.output and "Convergence failed" in failed.output
    lines = xfoil_polar_text().splitlines()
    fake_programs.writes = {"polar.txt": "\n".join(lines[:14]) + "\n"}          # header + 2 rows
    few = _run(aeronautics_tools.AeroRunTool(), {"program": "xfoil", "args": {"naca": "2412"}}, _context(services))
    assert few.ok and "few converged points" in few.output


# --------------------------------------------------------------------------- #
# AVL
# --------------------------------------------------------------------------- #

def test_avl_from_a_file_copies_only_neighbour_afiles(services, tmp_path, fake_programs):
    project = tmp_path / "plane"
    project.mkdir()
    (project / "wing.dat").write_text("wing\n1 0\n0 0\n1 0\n")
    (tmp_path / "secret.dat").write_text("outside")
    source = project / "plane.avl"
    source.write_text("plane\nSURFACE\nWing\nSECTION\nAFILE\nwing.dat\nSECTION\nAFILE\n../secret.dat\n")
    fake_programs.writes = {"forces.txt": AVL_FORCES, "stability.txt": AVL_STABILITY}
    result = _run(aeronautics_tools.AeroRunTool(), {"program": "avl", "path": str(source), "args": {"alpha_deg": 4}},
                  _context(services))
    assert result.ok, result.output
    folder = fake_programs.calls[0]["cwd"]
    assert (folder / "wing.dat").is_file() and not (folder / "secret.dat").exists()
    assert (folder / "aircraft.avl").read_text() == source.read_text()
    assert "LOAD aircraft.avl" in fake_programs.calls[0]["stdin"] and "A A 4" in fake_programs.calls[0]["stdin"]
    data = json.loads(re.search(r"Result: (\{.*\})", result.output).group(1))
    assert data["forces"]["CLtot"] == 0.4821 and data["forces"]["e"] == 0.9712
    assert data["stability"]["Xnp"] == 0.311 and data["stability"]["Cma"] == -1.2
    assert {f.name for f in result.files} == {"forces.txt", "stability.txt"}


def test_avl_from_surfaces_without_stability(services, fake_programs):
    fake_programs.writes = {"forces.txt": AVL_FORCES}
    surfaces = [{"name": "Wing", "sections": [{"xle": 0, "yle": 0, "zle": 0, "chord": 1.0, "naca": "2412"},
                                              {"xle": 0, "yle": 5, "zle": 0, "chord": 0.6, "naca": "2412"}]}]
    result = _run(aeronautics_tools.AeroRunTool(), {"program": "avl", "args": {
        "name": "glider", "sref": 8, "cref": 0.8, "bref": 10, "surfaces": surfaces}}, _context(services))
    assert result.ok, result.output
    written = (fake_programs.calls[0]["cwd"] / "aircraft.avl").read_text()
    assert written.startswith("glider") and "8 0.8 10" in written
    assert "stability" not in result.output.split("Created:")[0] and len(result.files) == 1


def test_avl_without_forces_fails(services, fake_programs):
    fake_programs.stdout = "** Error: no surfaces"
    surfaces = [{"name": "Wing", "sections": [{"xle": 0, "yle": 0, "zle": 0, "chord": 1.0},
                                              {"xle": 0, "yle": 5, "zle": 0, "chord": 1.0}]}]
    result = _run(aeronautics_tools.AeroRunTool(), {"program": "avl", "args": {
        "sref": 10, "cref": 1, "bref": 10, "surfaces": surfaces}}, _context(services))
    assert not result.ok and "AVL wrote no forces file" in result.output and "no surfaces" in result.output


# --------------------------------------------------------------------------- #
# JSBSim
# --------------------------------------------------------------------------- #

def test_jsbsim_script_run(services, tmp_path, fake_programs):
    root = tmp_path / "jsbsim"
    (root / "scripts").mkdir(parents=True)
    script = root / "scripts" / "c172_cruise.xml"
    script.write_text("<runscript/>")
    fake_programs.writes = {"output.csv": "time,altitude\n0,1000\n"}
    fake_programs.stdout = "Simulation complete"
    result = _run(aeronautics_tools.AeroRunTool(), {"program": "jsbsim", "path": str(script),
                                                    "args": {"end_time": 30}}, _context(services))
    assert result.ok, result.output
    command = fake_programs.calls[0]["command"]
    assert command[1] == f"--root={root}" and command[2] == f"--script={script}" and command[3] == "--end=30.0"
    assert [f.name for f in result.files] == ["output.csv"] and "Simulation complete" in result.output


def test_jsbsim_needs_a_script_and_reports_failures(services, tmp_path, fake_programs):
    no_script = _run(aeronautics_tools.AeroRunTool(), {"program": "jsbsim"}, _context(services))
    assert not no_script.ok and "the JSBSim script XML" in no_script.output
    script = tmp_path / "s.xml"
    script.write_text("<runscript/>")
    fake_programs.code, fake_programs.stderr = 1, "aircraft not found"
    failed = _run(aeronautics_tools.AeroRunTool(), {"program": "jsbsim", "path": str(script),
                                                    "root": str(tmp_path)}, _context(services))
    assert not failed.ok and "JSBSim failed: aircraft not found" in failed.output
    assert fake_programs.calls[-1]["command"][1] == f"--root={tmp_path}"


# --------------------------------------------------------------------------- #
# The tool's refusals
# --------------------------------------------------------------------------- #

def test_unknown_program_missing_program_and_missing_path(services, tmp_path, fake_programs, monkeypatch):
    tool = aeronautics_tools.AeroRunTool()
    unknown = _run(tool, {"program": "fluent"}, _context(services))
    assert not unknown.ok and "unknown program 'fluent'" in unknown.output
    gone = _run(tool, {"program": "avl", "path": str(tmp_path / "none.avl")}, _context(services))
    assert not gone.ok and "not found:" in gone.output
    monkeypatch.setattr(run_module, "_program", lambda key: None)
    missing = _run(tool, {"program": "avl"}, _context(services))
    assert not missing.ok and "avl not found on this computer" in missing.output
    assert fake_programs.calls == []
    assert "run xfoil" in tool.permission_summary({"program": "xfoil"})


def test_run_program_rejects_an_unknown_key(services, fake_programs):
    with pytest.raises(AeroError, match="program: one of xfoil, avl, jsbsim"):
        run_module._run_program("fluent", {}, {}, _context(services), "/opt/fake/fluent")


# --------------------------------------------------------------------------- #
# Process wrapper and sandbox prefix
# --------------------------------------------------------------------------- #

def test_process_wrapper_errors(monkeypatch, tmp_path):
    from engine.core.platform import processes

    def timeout(*args, **kwargs):
        raise subprocess.TimeoutExpired(args[0], kwargs["timeout"])

    monkeypatch.setattr(processes, "run", timeout)
    with pytest.raises(AeroError, match="xfoil did not finish in 5 s"):
        run_module._run(["/opt/x/xfoil"], None, "", tmp_path, 5)

    def unstartable(*args, **kwargs):
        raise FileNotFoundError("no such file")

    monkeypatch.setattr(processes, "run", unstartable)
    with pytest.raises(AeroError, match="avl not started: no such file"):
        run_module._run(["/opt/x/avl"], ["bwrap"], "", tmp_path, 5)
    seen = []
    monkeypatch.setattr(processes, "run", lambda command, **kwargs: seen.append(command) or SimpleNamespace(
        returncode=0, stdout="ok", stderr=""))
    assert run_module._run(["/opt/x/avl"], ["sandbox", "--"], "QUIT\n", tmp_path, 5).stdout == "ok"
    assert seen == [["sandbox", "--", "/opt/x/avl"]]


def test_sandbox_prefix_keeps_the_network_off(monkeypatch, tmp_path):
    import engine.sandbox.core as sandbox_core

    asked = {}
    monkeypatch.setattr(sandbox_core, "sandbox_prefix_for", lambda context, **kwargs: asked.update(kwargs) or ["sb"])
    folder = tmp_path / "run"
    assert run_module._prefix(object(), "/opt/xfoil/bin/xfoil", folder, [tmp_path / "in"]) == ["sb"]
    assert asked["network"] is False and asked["extra_writable"] == [folder] and asked["cwd"] == folder
    assert Path("/opt/xfoil").resolve() in asked["readable"]
