"""
Print checks of a mesh read from a file (STL / 3MF / OBJ / PLY / glTF through engine/formats/mesh3d), the best orientation
and the split plan of a model larger than the bed.

check(): per part watertight / manifold / inverted normals / degenerate triangles (mesh3d.part_stats), the size
against the build volume (also turned 90 degrees on the bed), the overhang share beyond the support angle, the solid
volume (resin volume, filament estimate) and the parts that would float above the bed.

orientations(): every candidate rotation is scored on the turned mesh: the 6 axis-aligned directions plus the
directions that put each of the largest flat faces (welded coplanar groups of triangles by normal) down on the bed.
Score = overhang area needing supports (mm2) + a height term (taller prints take longer and are less stable) - the
area lying on the bed (adhesion). The weights are stated in the result; ties keep the original orientation.
For resin the bed contact counts against (peel forces on large flat layers), and a tilt of 30-45 degrees is advised.

split_plan(): the number of pieces per axis so that each fits the build volume with a margin, and the cut planes;
the cutting itself needs trimesh (an optional engine library) or the slicer's cut tool.
"""

from __future__ import annotations

import math

import numpy as np

from engine.domains.engineering.fabrication import FabricationError
from engine.formats.mesh3d.mesh import Model, model_bounds, overhang_share, part_stats, triangle_areas_normals

HEIGHT_WEIGHT = 2.0                  # mm2 of overhang equivalent to 1 mm of height x the footprint's square root
MAX_CANDIDATES = 26


def _mm_scale(model: Model) -> float:
    return {"m": 1000.0, "cm": 10.0, "in": 25.4, "ft": 304.8, "um": 0.001}.get(model.units, 1.0)


def print_frame(model: Model) -> np.ndarray:
    """The 4x4 transform from the file's frame to the printer's (millimetres, Z up): a Y-up mesh (OBJ) is turned
    (x, y, z) -> (x, -z, y), as check() reads it (review 2026-10-29)."""
    scale = _mm_scale(model)
    turn = np.array([[1.0, 0, 0], [0, 0, -1.0], [0, 1.0, 0]]) if model.up_axis.upper() == "Y" else np.eye(3)
    frame = np.eye(4)
    frame[:3, :3] = turn * scale
    return frame


def check(model: Model, build_volume=(220.0, 220.0, 250.0), overhang_angle: float = 45.0) -> dict:
    if not model.parts:
        raise FabricationError("the file holds no mesh")
    scale = _mm_scale(model)
    stats = [part_stats(part) for part in model.parts]
    bounds = model_bounds(model)
    if bounds is None:
        raise FabricationError("the file holds no triangles")
    triangles = model.triangles() * scale
    if model.up_axis.upper() == "Y":
        triangles = np.stack([triangles[..., 0], -triangles[..., 2], triangles[..., 1]], axis=-1)
    # the size in the printer's frame (Z up), not the file's: a Y-up mesh is measured turned (review 2026-10-29)
    size = [float(v) for v in np.ptp(triangles.reshape(-1, 3), axis=0)] if len(triangles) else \
        [float(v) for v in (bounds[1] - bounds[0]) * scale]
    bx, by, bz = build_volume
    fits = size[0] <= bx and size[1] <= by and size[2] <= bz
    fits_turned = size[1] <= bx and size[0] <= by and size[2] <= bz
    bed = float(triangles[:, :, 2].min()) if len(triangles) else 0.0
    overhang = overhang_share(triangles, overhang_angle, bed_z=bed)
    problems, advice = [], []
    for s in stats:
        if not s.watertight:
            problems.append(f"part '{s.name}' is not closed ({s.boundary_edges} open edges, {s.nonmanifold_edges} "
                            "non-manifold edges): repair it (fab_model action=repair) before slicing")
        if s.inverted:
            problems.append(f"part '{s.name}' has its normals pointing inwards: repair flips them")
        if s.degenerate:
            advice.append(f"part '{s.name}' has {s.degenerate} degenerate triangles (harmless for most slicers)")
    if not fits:
        problems.append("DOES NOT FIT the build volume" + (" as it is, but fits turned 90 degrees on the bed"
                                                            if fits_turned else ": scale it, reorient it or split it"))
    if overhang > 0.05:
        advice.append(f"{overhang * 100:.0f}% of the surface overhangs beyond {overhang_angle:g} degrees: supports or "
                      "a better orientation (fab_model action=orient)")
    volume_mm3 = sum((s.volume or 0.0) for s in stats) * scale ** 3
    area_mm2 = sum(s.area for s in stats) * scale ** 2
    return {"units": model.units or "mm (assumed: the file does not say)", "parts": len(stats),
            "triangles": sum(s.triangles for s in stats),
            "size_mm": [round(v, 3) for v in size], "build_volume_mm": list(build_volume), "fits": fits,
            "fits_turned_90": fits_turned, "watertight": all(s.watertight for s in stats),
            "volume_cm3": round(volume_mm3 / 1000, 3) if all(s.watertight for s in stats) else None,
            "area_cm2": round(area_mm2 / 100, 2), "overhang_share": round(overhang, 4),
            "overhang_angle_deg": overhang_angle, "problems": problems, "advice": advice}


def rotation_to_down(direction: np.ndarray) -> np.ndarray:
    """The rotation matrix that turns `direction` to (0, 0, -1) (Rodrigues)."""
    d = np.asarray(direction, dtype=float)
    d = d / (np.linalg.norm(d) or 1.0)
    target = np.array([0.0, 0.0, -1.0])
    v = np.cross(d, target)
    c = float(np.dot(d, target))
    if np.linalg.norm(v) < 1e-12:
        return np.eye(3) if c > 0 else np.diag([1.0, -1.0, -1.0])
    vx = np.array([[0, -v[2], v[1]], [v[2], 0, -v[0]], [-v[1], v[0], 0]])
    return np.eye(3) + vx + vx @ vx * (1.0 / (1.0 + c))


def _candidates(triangles: np.ndarray) -> list[np.ndarray]:
    areas, normals = triangle_areas_normals(triangles)
    directions = [np.array(v, dtype=float) for v in ((0, 0, -1), (0, 0, 1), (1, 0, 0), (-1, 0, 0), (0, 1, 0),
                                                       (0, -1, 0))]
    if len(areas):
        keys = np.round(normals, 3)
        unique, inverse = np.unique(keys, axis=0, return_inverse=True)
        sums = np.bincount(inverse.reshape(-1), weights=areas)
        for index in np.argsort(sums)[::-1][:MAX_CANDIDATES - 6]:
            normal = unique[index]
            if np.linalg.norm(normal) > 0.5 and not any(np.allclose(normal, d, atol=1e-3) for d in directions):
                directions.append(normal / np.linalg.norm(normal))
    return directions


def orientations(model: Model, overhang_angle: float = 45.0, technology: str = "fdm", top: int = 5) -> dict:
    triangles = model.triangles() * _mm_scale(model)
    if not len(triangles):
        raise FabricationError("the file holds no triangles")
    results = []
    for direction in _candidates(triangles):
        rotation = rotation_to_down(direction)
        turned = triangles @ rotation.T
        z = turned[:, :, 2]
        bed = float(z.min())
        height = float(z.max() - bed)
        areas, normals = triangle_areas_normals(turned)
        on_bed = (np.abs(z.max(axis=1) - bed) <= max(height, 1.0) * 1e-4)
        contact = float(areas[on_bed].sum())
        steep = (normals[:, 2] < -math.cos(math.radians(90.0 - overhang_angle)) + 1e-9) & ~on_bed
        overhang = float(areas[steep].sum())
        footprint = float(np.ptp(turned[:, :, 0]) * np.ptp(turned[:, :, 1])) or 1.0
        if technology == "resin":
            score = overhang + HEIGHT_WEIGHT * 0.25 * height * math.sqrt(footprint) + contact
        else:
            score = overhang + HEIGHT_WEIGHT * height * math.sqrt(footprint) * 0.1 - contact
        results.append({"down_direction": [round(float(v), 4) for v in direction],
                        "rotation_matrix": [[round(float(v), 6) for v in row] for row in rotation],
                        "height_mm": round(height, 2), "overhang_mm2": round(overhang, 1),
                        "bed_contact_mm2": round(contact, 1), "score": round(score, 1)})
    results.sort(key=lambda r: r["score"])
    advice = ("resin: tilt the chosen orientation by 30-45 degrees so no large flat layer peels at once, and keep "
              "cosmetic faces away from the supports") if technology == "resin" else (
        "FDM: the strongest direction is along the layers; turn the part so the loads do not split the layers")
    return {"technology": technology, "best": results[0], "ranking": results[:top],
            "score": ("overhang mm2 + height term - bed contact (FDM)" if technology != "resin"
                      else "overhang mm2 + height term + bed contact (resin peel)"),
            "advice": advice}


def apply_rotation(model: Model, rotation: np.ndarray) -> Model:
    """A copy of the model turned and put on the bed (lowest point z = 0)."""
    from engine.formats.mesh3d.mesh import as_part

    parts = []
    for part in model.parts:
        parts.append(as_part(part.name, part.vertices @ np.asarray(rotation).T, part.faces, part.color,
                             part.material))
    turned = Model(parts=parts, units=model.units, up_axis="Z", source_format=model.source_format)
    bounds = model_bounds(turned)
    if bounds is not None:
        for part in turned.parts:
            part.vertices = part.vertices - np.array([0.0, 0.0, bounds[0][2]])
    return turned


def split_plan(size_mm: list[float], build_volume=(220.0, 220.0, 250.0), margin_mm: float = 5.0) -> dict:
    if any(v <= 0 for v in size_mm) or any(v <= 2 * margin_mm for v in build_volume):
        raise FabricationError("sizes must be positive and the build volume larger than the margins")
    pieces = [max(1, math.ceil(s / (b - margin_mm))) for s, b in zip(size_mm, build_volume)]
    cuts = {axis: [round(size_mm[i] * k / pieces[i], 2) for k in range(1, pieces[i])] for i, axis in enumerate("XYZ")}
    return {"pieces_per_axis": dict(zip("XYZ", pieces)), "total_pieces": int(np.prod(pieces)),
            "cut_planes_mm_from_min": cuts,
            "advice": "add alignment pins or dovetails at the cuts (holes 0.2-0.3 mm larger than the pins), and "
                      "glue with the right adhesive for the material"}
