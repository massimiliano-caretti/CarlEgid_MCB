"""The FabModelTool tool."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

from engine.domains.framework.operation_specs import obj
from engine.tools.framework.base import ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations
from engine.tools.framework.operations import OperationSpec

from engine.domains.engineering.fabrication.tools.common import _FabTool, _json, _machine, _output, _path, _require
from engine.core.service_views import SettingsView


CAP_ENGINES = ("mapbox_earcut", "manifold3d", "triangle")    # trimesh's triangulation engines (cut faces closed)


def cap_engine_installed() -> bool:
    return any(name in sys.modules or importlib.util.find_spec(name) is not None for name in CAP_ENGINES)


MESH_FOR_PRINT = (".stl", ".3mf", ".obj", ".ply", ".off", ".glb", ".gltf")
MODEL_SPECS = {
    "check": OperationSpec("Print checks of the mesh (writes nothing)", obj()),
    "orient": OperationSpec("Best orientation for printing; the turned mesh written as <name>_oriented.stl", obj()),
    "repair": OperationSpec("Mesh repair with trimesh (+ pymeshfix); written as <name>_repaired.stl", obj()),
    "split": OperationSpec("Cut into pieces that fit the build volume; written as <name>_part<N>.stl", obj()),
}


# --------------------------------------------------------------------------- #
# fab_model
# --------------------------------------------------------------------------- #

class FabModelTool(_FabTool):
    name = "fab_model"
    group = "documents"
    path_scope = "file_read"
    description = ("Prepare a 3D mesh (STL, 3MF, OBJ, PLY, OFF, glTF / GLB) for printing: check (watertight / "
                   "manifold parts, inverted normals, size against the build volume, overhang share, volume and "
                   "area, floating parts), orient (candidate rotations scored by CarlEgid's code on overhang area, "
                   "height and bed contact; the best one written as a new STL), repair (trimesh, then pymeshfix if "
                   "still open) or split (cut planes so every piece fits the bed, pieces written as STL files). "
                   "repair and split use trimesh / pymeshfix when installed (availability: doctor / capability "
                   "discovery). New files go to the chat's outputs; the source is not changed. Build volume: "
                   "build_volume_mm, else the declared machine's (fab_workshop), else the model3d.build_volume_mm "
                   "setting. STEP / FCStd: export a mesh first. To slice use fab_slice; split plan from sizes only: "
                   "fab_compute action=split_plan.")
    input_schema = {"type": "object", "properties": {
        "action": {"type": "string", "enum": list(MODEL_SPECS), "default": "check",
                   "description": "What to do with the mesh"},
        "path": {"type": "string", "description": "The mesh file (workspace-relative or absolute path)"},
        "machine": {"type": "string", "description": "Name of a machine declared with fab_workshop (its build "
                    "volume); omitted: the only declared machine of the technology"},
        "technology": {"type": "string", "default": "fdm",
                       "description": "Printing technology, fdm or resin (orientation scoring, machine lookup; any "
                                      "other value is scored as fdm)"},
        "overhang_angle": {"type": "number", "description": "Support angle in degrees from vertical (faces "
                           "leaning further need supports); omitted: the model3d.overhang_angle_deg setting"},
        "build_volume_mm": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3,
                            "description": "Build volume [x, y, z], mm"}},
        "required": ["path"]}
    operation_key = "action"
    operations = MODEL_SPECS
    annotations = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=False,
                                  open_world_hint=False)

    def compute(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.engineering.fabrication import FabricationError, printability
        from engine.formats.mesh3d.readers import read_model
        from engine.formats.mesh3d.scene import write_stl

        path = _path(arguments, context)
        if path.suffix.lower() not in MESH_FOR_PRINT:
            raise FabricationError(f"a mesh is needed ({', '.join(MESH_FOR_PRINT)}); STEP / FCStd: export an STL "
                                   "from the CAD first")
        technology = str(arguments.get("technology") or "fdm")
        declared = _machine(context, str(arguments.get("machine") or ""), technology) or {}
        services: SettingsView = context.services
        volume = tuple(arguments.get("build_volume_mm") or declared.get("size_mm")
                       or services.settings.model3d.build_volume_mm)
        angle = float(arguments.get("overhang_angle") or services.settings.model3d.overhang_angle_deg)
        action = str(arguments.get("action") or "check")
        if action in ("repair", "split"):
            return self._trimesh(action, path, volume, context)
        model = read_model(path)
        if action == "check":
            result = printability.check(model, volume, angle)
            if declared.get("name"):
                result["machine"] = declared["name"]
            return ToolResult(_json(result))
        if action == "orient":
            import numpy as np

            ranking = printability.orientations(model, angle, technology)
            turned = printability.apply_rotation(model, np.array(ranking["best"]["rotation_matrix"]))
            target = _output(context, f"{path.stem}_oriented", ".stl")
            write_stl(turned, target, f"{path.stem} oriented by CarlEgid")
            ranking["written"] = str(target)
            return ToolResult(_json(ranking), files=[target])
        raise FabricationError("action must be check, orient, repair or split")

    def _trimesh(self, action: str, path: Path, volume, context: ToolContext) -> ToolResult:
        problem = _require(context, ["trimesh"])
        if problem:
            return ToolResult.failure(problem)
        if action == "split" and not cap_engine_installed():
            # trimesh closes each cut face with a triangulation engine it does not bring itself
            return ToolResult.failure("Cutting the model needs one of the Python packages " + ", ".join(CAP_ENGINES)
                                      + " (none is installed), so trimesh can close the cut faces. Nothing was "
                                      "written. The cut planes from the sizes alone: fab_compute split_plan.")
        import numpy as np
        import trimesh

        mesh = trimesh.load(str(path), force="mesh")
        if action == "split":                             # cut in the printer's frame: mm, Z up (review 2026-10-29)
            from engine.domains.engineering.fabrication.printability import print_frame
            from engine.formats.mesh3d.readers import read_model

            mesh.apply_transform(print_frame(read_model(path)))
        if action == "repair":
            before = {"watertight": bool(mesh.is_watertight), "faces": int(len(mesh.faces))}
            mesh.merge_vertices()
            mesh.update_faces(mesh.nondegenerate_faces())
            mesh.update_faces(mesh.unique_faces())
            trimesh.repair.fix_normals(mesh)
            trimesh.repair.fill_holes(mesh)
            used = "trimesh"
            if not mesh.is_watertight and not _require(context, ["pymeshfix"]):
                import pymeshfix

                fixer = pymeshfix.MeshFix(np.asarray(mesh.vertices), np.asarray(mesh.faces))
                fixer.repair()
                mesh = trimesh.Trimesh(fixer.v, fixer.f)
                used = "trimesh + pymeshfix"
            target = _output(context, f"{path.stem}_repaired", ".stl")
            mesh.export(str(target))
            return ToolResult(_json({"tool": used, "before": before,
                                     "after": {"watertight": bool(mesh.is_watertight), "faces": int(len(mesh.faces))},
                                     "written": str(target)}), files=[target])
        from engine.domains.engineering.fabrication import printability

        size = [float(v) for v in mesh.extents]
        plan = printability.split_plan(size, volume)
        low = mesh.bounds[0]
        pieces = [mesh]
        for axis, cuts in zip(range(3), plan["cut_planes_mm_from_min"].values()):
            for cut in cuts:
                normal = np.zeros(3)
                normal[axis] = 1.0
                origin = np.array(low, dtype=float)
                origin[axis] += cut
                next_pieces = []
                for piece in pieces:
                    for side in (normal, -normal):
                        part = trimesh.intersections.slice_mesh_plane(piece, side, origin, cap=True)
                        if part is not None and len(part.faces):
                            next_pieces.append(part)
                pieces = next_pieces
        written = []
        for index, piece in enumerate(pieces, 1):
            target = _output(context, f"{path.stem}_part{index}", ".stl")
            piece.export(str(target))
            written.append(target)
        plan["written"] = [str(p) for p in written]
        return ToolResult(_json(plan), files=written)
