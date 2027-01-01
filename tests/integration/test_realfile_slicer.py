"""
T39: G-code from a real slicer, the CuraEngine of the cura-slicer snap (4.13.2 on the owner's computer), skipped where
that snap is missing (docs/research/2026-12-01-tools_formats-slicer.md).

1. The command line of engine/formats/mesh3d/programs.py: the snap's launcher, as model3d.slicer would name it, is
   recognised as CuraEngine (it was taken for PrusaSlicer) and replaced by the program inside the snap; a 20 mm cube
   (binary STL) is sliced with the stock Creality Ender-3 definition. The G-code has its layers, an extruder
   temperature and extrusion moves, the extruder train was found (1.75 mm filament: without the search path CuraEngine
   silently used fdmextruder's 2.85 mm and 2.65 times too little plastic) and the cube is in the middle of the bed;
   the header placeholders (;TIME:6666...) are removed, the moves untouched.
   The files are written in a NON-hidden folder of HOME, removed afterwards: the snap's launcher is confined to those
   (it can read neither ~/.claude_tmp nor the snap's private /tmp), so the same folder also works with the launcher.
2. create_3d_model's slicing step in CarlEgid's own task sandbox (bubblewrap, network off), where the snap's launcher
   cannot start at all (snap-confine refuses no_new_privs): the program inside the snap runs there with its library
   folders, and the result warns about the placeholder CuraEngine leaves in the end G-code ({machine_depth}).
3. fab_slice (the fabrication agent's tool) with a layer-height override: its analysis no longer reports CuraEngine's
   6666 s placeholder as the slicer's estimate.
"""

from __future__ import annotations

import asyncio
import os
import re
import shutil
import struct
import subprocess
import uuid
from pathlib import Path

import pytest

from engine.formats.mesh3d import programs

LAUNCHER = Path("/snap/bin/cura-slicer.cura-engine")
RESOURCES = Path("/snap/cura-slicer/current/usr/share/cura/resources")
ENDER3 = RESOURCES / "definitions" / "creality_ender3.def.json"
BED_CENTRE = 117.5                       # creality_ender3: machine_width = machine_depth = 235

pytestmark = pytest.mark.skipif(not (LAUNCHER.exists() and ENDER3.is_file()),
                                reason="the cura-slicer snap is not installed (sudo snap install cura-slicer)")


def _cube_stl(path: Path, size: float = 20.0) -> None:
    """A closed binary STL cube from (0, 0, 0) to (size, size, size), outward normals."""
    v = [(0, 0, 0), (size, 0, 0), (size, size, 0), (0, size, 0), (0, 0, size), (size, 0, size), (size, size, size),
         (0, size, size)]
    faces = [(0, 2, 1), (0, 3, 2), (4, 5, 6), (4, 6, 7), (0, 1, 5), (0, 5, 4), (1, 2, 6), (1, 6, 5), (2, 3, 7),
             (2, 7, 6), (3, 0, 4), (3, 4, 7)]
    with path.open("wb") as handle:
        handle.write(b"\0" * 80 + struct.pack("<I", len(faces)))
        for face in faces:
            handle.write(struct.pack("<3f", 0, 0, 0))
            for index in face:
                handle.write(struct.pack("<3f", *v[index]))
            handle.write(b"\0\0")


def _summary(gcode: Path) -> dict:
    """Layers, temperatures, total extrusion and the extent of the extruding moves of the printed layers."""
    text = gcode.read_text(encoding="utf-8", errors="replace")
    xs, ys, e_max, printing = [], [], 0.0, False
    for line in text.splitlines():
        if line.startswith(";LAYER:"):
            printing = True
        code = line.split(";", 1)[0]
        if not printing or not code.startswith(("G0", "G1")):
            continue
        words = dict(re.findall(r"([XYZE])(-?\d+(?:\.\d+)?)", code))
        if "E" in words:
            e_max = max(e_max, float(words["E"]))
            if "X" in words and "Y" in words:
                xs.append(float(words["X"]))
                ys.append(float(words["Y"]))
    return {"layers": len(re.findall(r"^;LAYER:\d+", text, re.M)),
            "temperatures": [float(t) for t in re.findall(r"^M10[49] S(\d+(?:\.\d+)?)", text, re.M)],
            "e_max": e_max, "x": (min(xs), max(xs)) if xs else None, "y": (min(ys), max(ys)) if ys else None}


@pytest.fixture()
def home_folder():
    folder = Path.home() / f"carlegid_slicer_test_{uuid.uuid4().hex[:8]}"
    folder.mkdir()
    try:
        yield folder
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def test_snap_curaengine_slices_a_cube(home_folder):
    kind, executable = programs.find_slicer(str(LAUNCHER))
    assert kind == "cura" and executable.endswith("/usr/bin/CuraEngine") and "/snap/cura-slicer/" in executable
    stl, gcode = home_folder / "cube.stl", home_folder / "cube.gcode"
    _cube_stl(stl)
    command = programs.slicer_command(kind, executable, stl, gcode, str(ENDER3))
    assert isinstance(command, list) and "center_object=true" in command
    env, _folders = programs.slicer_environment(kind, executable, str(ENDER3))
    run = subprocess.run(command, env={**os.environ, **env}, capture_output=True, text=True, timeout=180)
    assert run.returncode == 0, run.stderr[-2000:]
    assert gcode.is_file() and gcode.stat().st_size > 10_000
    # the extruder train of the definition was loaded: 1.75 mm filament, never fdmextruder's 2.85 mm
    log = run.stdout + run.stderr
    assert 'material_diameter="1.75"' in log and 'material_diameter="2.85"' not in log
    summary = _summary(gcode)
    assert summary["layers"] >= 90                              # 20 mm in layers of at most 0.2 mm
    assert any(180 <= t <= 260 for t in summary["temperatures"])
    # about 1890 mm of 1.75 mm filament for this cube and its brim (about 710 with the 2.85 mm fallback)
    assert summary["e_max"] > 1200
    for low, high in (summary["x"], summary["y"]):
        assert 0 <= low < high <= 235 and abs((low + high) / 2 - BED_CENTRE) < 1.0
    assert programs.unresolved_placeholders(gcode) == ["{machine_depth}"]
    # the header CuraEngine leaves for Cura's window to fill: 8 placeholder lines removed, the rest kept
    assert ";TIME:6666" in gcode.read_text(encoding="utf-8")[:2000]
    size = gcode.stat().st_size
    assert programs.drop_cura_header_placeholders(gcode) == 8
    text = gcode.read_text(encoding="utf-8")
    assert ";TIME:" not in text[:2000] and text.startswith(";FLAVOR:Marlin") and ";Layer height:" in text[:2000]
    assert _summary(gcode) == summary and gcode.stat().st_size < size
    assert programs.drop_cura_header_placeholders(gcode) == 0


def test_create_3d_model_slices_inside_the_task_sandbox(services, monkeypatch):
    from engine.tools.framework.base import ToolContext
    from engine.tools.media.model3d import Create3DModelTool

    if shutil.which("bwrap") is None:
        pytest.skip("bubblewrap is not installed: the sandbox case needs it")
    services.settings.agent.sandbox = "task"
    services.settings.model3d.slicer = str(LAUNCHER)
    services.settings.model3d.slicer_config = str(ENDER3)
    services.settings.model3d.slicer_timeout_s = 180

    async def emit(event):
        return None

    context = ToolContext(conversation_id="slicer-real", model_name="m", services=services, emit=emit)
    scene = {"name": "cube", "parts": [{"name": "cube", "shape": "box", "size": [20, 20, 20], "color": "red"}]}
    result = asyncio.run(Create3DModelTool().run({"scene": scene, "formats": ["stl", "gcode"]}, context))
    gcode = next((f for f in result.files if f.suffix == ".gcode"), None)
    assert gcode is not None, result.output
    assert "sliced by CuraEngine" in result.output and "{machine_depth}" in result.output
    summary = _summary(gcode)
    assert summary["layers"] >= 90 and summary["e_max"] > 1200
    assert ";TIME:6666" not in gcode.read_text(encoding="utf-8")[:2000]


def test_fab_slice_reports_no_placeholder_estimate(services, monkeypatch):
    """fab_slice (the fabrication agent's slicer, off with the domain agents): CuraEngine's 6666 s is not an estimate."""
    from engine.domains.engineering.fabrication.tools import FabSliceTool
    from tests.unit.domains.engineering.fabrication.test_fabrication_agent import _context

    if shutil.which("bwrap") is None:
        pytest.skip("bubblewrap is not installed: the sandbox case needs it")
    services.settings.agent.sandbox = "task"
    services.settings.model3d.slicer = str(LAUNCHER)
    services.settings.model3d.slicer_timeout_s = 180
    context, _events = _context(services)
    stl = services.settings.paths.data_dir / "cube_fab.stl"
    _cube_stl(stl)
    result = asyncio.run(FabSliceTool().run({"path": str(stl), "profile": str(ENDER3), "layer_height": 0.2}, context))
    assert result.ok, result.output
    assert '"slicer": "CuraEngine"' in result.output and "layer_height" in result.output
    assert "Slicer's own estimate" not in result.output and "slicer_estimate" not in result.output
    assert "{machine_depth}" in result.output
    gcode = next(f for f in result.files if f.suffix == ".gcode")
    assert 90 <= _summary(gcode)["layers"] <= 110                  # 20 mm in 0.2 mm layers
