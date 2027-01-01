"""Placement of a scene (on the print bed, on the ground) and the printability report."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from engine.formats.mesh3d.mesh import fmt_number, overhang_share, part_stats

from engine.formats.mesh3d.scene.build import Scene


# --------------------------------------------------------------------------- #
# Placement and printability
# --------------------------------------------------------------------------- #

def print_offset(scene: Scene, build_volume=(220.0, 220.0, 250.0)) -> np.ndarray:
    """Shift that puts the model on the bed (lowest point at z = 0) in the middle of the build plate."""
    low, high = scene.bounds()
    centre = (low + high) / 2
    return np.array([build_volume[0] / 2 - centre[0], build_volume[1] / 2 - centre[1], -low[2]])


def ground_offset(scene: Scene) -> np.ndarray:
    """Shift that puts the model on the ground (z = 0), centred on the origin in X and Y (Blender, glTF)."""
    low, high = scene.bounds()
    centre = (low + high) / 2
    return np.array([-centre[0], -centre[1], -low[2]])


@dataclass
class Printability:
    size: tuple[float, float, float]
    fits: bool
    watertight: list[str]
    open_parts: list[str]
    thin: list[tuple[str, float]]
    overhang: float
    floating: list[str]
    overlapping: bool

    def text(self, build_volume, min_feature: float, overhang_angle: float) -> str:
        bx, by, bz = build_volume
        sx, sy, sz = self.size
        lines = [f"Printability (build volume {fmt_number(bx)} x {fmt_number(by)} x {fmt_number(bz)} mm, "
                 f"minimum feature {fmt_number(min_feature)} mm):"]
        lines.append(f"- size {fmt_number(sx)} x {fmt_number(sy)} x {fmt_number(sz)} mm: "
                     + ("fits the build volume" if self.fits else "DOES NOT FIT the build volume: scale it down or split it"))
        total = len(self.watertight) + len(self.open_parts)
        lines.append(f"- watertight parts: {len(self.watertight)} of {total}"
                     + (f" (open: {', '.join(self.open_parts)})" if self.open_parts else ""))
        lines.append("- thin features: " + (", ".join(f"{name} {fmt_number(value)} mm" for name, value in self.thin)
                                            + f" are below {fmt_number(min_feature)} mm and may not print"
                                            if self.thin else f"none below {fmt_number(min_feature)} mm"))
        advice = " (supports advised)" if self.overhang > 0.05 else ""
        lines.append(f"- overhangs: {self.overhang * 100:.0f}% of the surface faces down more steeply than "
                     f"{fmt_number(overhang_angle)} degrees{advice}")
        if self.floating:
            lines.append(f"- floating parts (touch neither the bed nor another part): {', '.join(self.floating)}")
        if self.overlapping:
            lines.append("- the parts overlap: slicers union overlapping parts into one solid when printing")
        return "\n".join(lines)


def _boxes_touch(a: tuple[np.ndarray, np.ndarray], b: tuple[np.ndarray, np.ndarray], tolerance: float) -> bool:
    return bool(np.all(a[0] <= b[1] + tolerance) and np.all(b[0] <= a[1] + tolerance))


def printability(scene: Scene, build_volume=(220.0, 220.0, 250.0), min_feature: float = 0.8,
                 overhang_angle: float = 45.0) -> Printability:
    model = scene.model(offset=print_offset(scene, build_volume))
    stats = [part_stats(p) for p in model.parts]
    low = np.min([s.bbox_min for s in stats], axis=0)
    high = np.max([s.bbox_max for s in stats], axis=0)
    size = tuple(float(v) for v in high - low)
    fits = all(size[i] <= build_volume[i] + 1e-6 for i in range(3))
    boxes = [(np.array(s.bbox_min), np.array(s.bbox_max)) for s in stats]
    tolerance = max(size) * 1e-4 if max(size) else 1e-6
    floating, overlapping = [], False
    for i, box_i in enumerate(boxes):
        touches = [j for j, box_j in enumerate(boxes) if j != i and _boxes_touch(box_i, box_j, tolerance)]
        overlapping = overlapping or bool(touches)
        if box_i[0][2] > low[2] + tolerance and not touches:
            floating.append(stats[i].name)
    return Printability(size, fits, [s.name for s in stats if s.watertight], [s.name for s in stats if not s.watertight],
                        [(p.name, p.thickness) for p in scene.parts if p.thickness < min_feature],
                        overhang_share(model.triangles(), overhang_angle, bed_z=float(low[2])), floating,
                        overlapping and len(stats) > 1)
