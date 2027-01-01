"""
engine/domains/engineering/fabrication/tools/model.py (L5.3c): fab_model on a light tool context with real STL files.
check / orient run CarlEgid's own code; repair / split need trimesh (and pymeshfix), which are optional and not in
the test environment: they run against a small box-mesh stand-in of those libraries installed in sys.modules, so
what is checked is the tool's own logic (the cut planes of the split plan applied in the printer's frame, one STL
per piece, the pymeshfix pass only for a mesh trimesh left open, the before / after report, new files only) and the
"not installed" answers when the libraries are missing.
"""

from __future__ import annotations

import asyncio
import json
import sys
import types
from pathlib import Path

import numpy as np
import pytest

from engine.domains.engineering.fabrication.tools.model import FabModelTool
from tests.unit.domains.engineering.fabrication.test_fab_compute_tool import context_for, declare


def _box_stl(path: Path, x: float, y: float, z: float) -> Path:
    from engine.formats.mesh3d.mesh import Model, as_part
    from engine.formats.mesh3d.primitives import box
    from engine.formats.mesh3d.scene import write_stl

    vertices, faces = box(x, y, z)
    write_stl(Model(parts=[as_part("box", vertices, faces)], units="mm"), path)
    return path


def run(context, **arguments):
    return asyncio.run(FabModelTool().run(arguments, context))


@pytest.fixture
def context(tmp_path):
    return context_for(tmp_path)


@pytest.fixture
def libraries(monkeypatch):
    """Which optional libraries the dependency probe finds (nothing is imported or installed for real)."""
    from engine.domains.framework import dependencies

    found: set[str] = set()
    dependencies.clear_cache()
    monkeypatch.setattr(dependencies, "_engine_module", lambda name: name in found)
    yield found
    dependencies.clear_cache()


# --------------------------------------------------------------------------- #
# check / orient (CarlEgid's code)
# --------------------------------------------------------------------------- #

def test_check_against_the_given_or_declared_volume(context, tmp_path):
    stl = _box_stl(tmp_path / "plate.stl", 230, 100, 10)
    data = json.loads(run(context, path=str(stl)).output)
    assert not data["fits"] and "machine" not in data                   # 230 mm on the 220 mm default bed
    assert json.loads(run(context, path=str(stl), build_volume_mm=[300, 300, 300]).output)["fits"]
    declare(context, name="Big", kind="fdm", size_mm=[350, 350, 350])
    declared = json.loads(run(context, path=str(stl), overhang_angle=60).output)
    assert declared["fits"] and declared["machine"] == "Big"


def test_orient_writes_a_new_file_and_keeps_the_source(context, tmp_path):
    stl = _box_stl(tmp_path / "tall.stl", 10, 10, 80)
    source = stl.read_bytes()
    result = run(context, action="orient", path=str(stl), technology="resin")
    data = json.loads(result.output)
    assert result.ok and result.files[0].name == "tall_oriented.stl" and data["written"] == str(result.files[0])
    assert result.files[0].parent == context.workspace / "outputs" and stl.read_bytes() == source


def test_refusals(context, tmp_path):
    step = tmp_path / "part.step"
    step.write_text("ISO-10303-21;")
    assert "export an STL" in run(context, path=str(step)).output
    assert "does not exist" in run(context, path=str(tmp_path / "none.stl")).output
    assert "path is required" in run(context, path="").output
    stl = _box_stl(tmp_path / "cube.stl", 20, 20, 20)
    bad = run(context, action="melt", path=str(stl))
    assert not bad.ok and "action must be check, orient, repair or split" in bad.output


def test_repair_and_split_without_trimesh(context, tmp_path, libraries):
    stl = _box_stl(tmp_path / "cube.stl", 20, 20, 20)
    for action in ("repair", "split"):
        result = run(context, action=action, path=str(stl))
        assert not result.ok and "trimesh is not installed" in result.output


# --------------------------------------------------------------------------- #
# A box-mesh stand-in of trimesh / pymeshfix
# --------------------------------------------------------------------------- #

class BoxMesh:
    """An axis-aligned box with the trimesh attributes the tool reads."""

    def __init__(self, low, high, watertight=True, faces=12):
        self.low, self.high = np.array(low, dtype=float), np.array(high, dtype=float)
        self.is_watertight = watertight
        self.faces = np.zeros((faces, 3), dtype=int)
        self.steps: list[str] = []

    @property
    def vertices(self):
        return np.array([[x, y, z] for x in (self.low[0], self.high[0]) for y in (self.low[1], self.high[1])
                         for z in (self.low[2], self.high[2])])

    @property
    def bounds(self):
        return np.array([self.low, self.high])

    @property
    def extents(self):
        return self.high - self.low

    def apply_transform(self, matrix):
        corners = self.vertices @ matrix[:3, :3].T + matrix[:3, 3]
        self.low, self.high = corners.min(axis=0), corners.max(axis=0)

    def merge_vertices(self):
        self.steps.append("merge")

    def nondegenerate_faces(self):
        return np.ones(len(self.faces), dtype=bool)

    def unique_faces(self):
        return np.ones(len(self.faces), dtype=bool)

    def update_faces(self, mask):
        self.faces = self.faces[mask]

    def export(self, path):
        Path(path).write_text(f"solid box {self.low.tolist()} {self.high.tolist()}\nendsolid\n")


def _stand_in(monkeypatch, mesh: BoxMesh, heals: bool):
    loaded = []

    def load(path, force=None):
        loaded.append((path, force))
        return mesh

    def fill_holes(target):
        target.steps.append("fill")
        target.is_watertight = target.is_watertight or heals

    def slice_mesh_plane(piece, normal, origin, cap=False):
        axis = int(np.argmax(np.abs(normal)))
        low, high = piece.low.copy(), piece.high.copy()
        if normal[axis] > 0:
            low[axis] = max(low[axis], origin[axis])
        else:
            high[axis] = min(high[axis], origin[axis])
        return BoxMesh(low, high) if high[axis] > low[axis] else None

    class MeshFix:
        def __init__(self, vertices, faces):
            self.v, self.f = vertices, faces

        def repair(self):
            self.f = np.zeros((12, 3), dtype=int)

    def from_arrays(vertices, faces):
        return BoxMesh(np.asarray(vertices).min(axis=0), np.asarray(vertices).max(axis=0), faces=len(faces))

    trimesh = types.ModuleType("trimesh")
    trimesh.load = load
    trimesh.Trimesh = from_arrays
    trimesh.repair = types.SimpleNamespace(fix_normals=lambda target: target.steps.append("normals"),
                                           fill_holes=fill_holes)
    trimesh.intersections = types.SimpleNamespace(slice_mesh_plane=slice_mesh_plane)
    monkeypatch.setitem(sys.modules, "trimesh", trimesh)
    monkeypatch.setitem(sys.modules, "pymeshfix", types.SimpleNamespace(MeshFix=MeshFix))
    monkeypatch.setitem(sys.modules, "mapbox_earcut", types.ModuleType("mapbox_earcut"))   # closes the cut faces
    return loaded


def test_repair_with_trimesh_alone(context, tmp_path, libraries, monkeypatch):
    libraries.add("trimesh")
    stl = _box_stl(tmp_path / "cube.stl", 20, 20, 20)
    mesh = BoxMesh([0, 0, 0], [20, 20, 20], watertight=False)
    loaded = _stand_in(monkeypatch, mesh, heals=True)
    result = run(context, action="repair", path=str(stl))
    data = json.loads(result.output)
    assert result.ok and data["tool"] == "trimesh" and data["before"] == {"watertight": False, "faces": 12}
    assert data["after"]["watertight"] and mesh.steps == ["merge", "normals", "fill"]
    assert result.files[0].name == "cube_repaired.stl" and result.files[0].is_file() and loaded == [(str(stl), "mesh")]


def test_repair_still_open_goes_through_pymeshfix_only_when_installed(context, tmp_path, libraries, monkeypatch):
    from engine.domains.framework import dependencies

    stl = _box_stl(tmp_path / "cube.stl", 20, 20, 20)
    libraries.add("trimesh")
    _stand_in(monkeypatch, BoxMesh([0, 0, 0], [20, 20, 20], watertight=False), heals=False)
    alone = json.loads(run(context, action="repair", path=str(stl)).output)
    assert alone["tool"] == "trimesh" and not alone["after"]["watertight"]
    libraries.add("pymeshfix")
    dependencies.clear_cache()                                          # the probe's earlier "no" is forgotten
    _stand_in(monkeypatch, BoxMesh([0, 0, 0], [20, 20, 20], watertight=False), heals=False)
    both = run(context, action="repair", path=str(stl))
    data = json.loads(both.output)
    assert data["tool"] == "trimesh + pymeshfix" and data["after"] == {"watertight": True, "faces": 12}
    assert both.files[0].name == "cube_repaired_2.stl"                  # never overwrites the first repair


def test_split_cuts_along_the_plan_in_the_printer_frame(context, tmp_path, libraries, monkeypatch):
    libraries.add("trimesh")
    stl = _box_stl(tmp_path / "beam.stl", 300, 100, 100)
    mesh = BoxMesh([0, 0, 0], [300, 100, 100])
    _stand_in(monkeypatch, mesh, heals=True)
    result = run(context, action="split", path=str(stl))
    data = json.loads(result.output)
    assert result.ok and data["pieces_per_axis"] == {"X": 2, "Y": 1, "Z": 1}
    assert data["cut_planes_mm_from_min"]["X"] == [150.0]
    assert [p.name for p in result.files] == ["beam_part1.stl", "beam_part2.stl"]
    assert data["written"] == [str(p) for p in result.files]
    assert "[150.0, 100.0, 100.0]" in result.files[0].read_text() + result.files[1].read_text()


def test_split_of_a_model_that_fits_writes_one_piece(context, tmp_path, libraries, monkeypatch):
    libraries.add("trimesh")
    stl = _box_stl(tmp_path / "cube.stl", 20, 20, 20)
    _stand_in(monkeypatch, BoxMesh([0, 0, 0], [20, 20, 20]), heals=True)
    result = run(context, action="split", path=str(stl), build_volume_mm=[100, 100, 100])
    assert result.ok and json.loads(result.output)["total_pieces"] == 1 and len(result.files) == 1


def test_split_without_a_triangulation_engine_says_so(context, tmp_path, libraries, monkeypatch):
    """Agent review I181: trimesh needs mapbox_earcut / manifold3d / triangle to close the cut faces."""
    from engine.domains.engineering.fabrication.tools import model

    libraries.add("trimesh")
    stl = _box_stl(tmp_path / "beam.stl", 300, 100, 100)
    _stand_in(monkeypatch, BoxMesh([0, 0, 0], [300, 100, 100]), heals=True)
    monkeypatch.delitem(sys.modules, "mapbox_earcut")
    monkeypatch.setattr(model, "CAP_ENGINES", ("carlegid_no_such_engine",))
    result = run(context, action="split", path=str(stl))
    assert not result.ok and "Nothing was written" in result.output and not result.files
