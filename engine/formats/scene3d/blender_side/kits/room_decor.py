"""
A dressed room's curtains (the setting kit calls curtains() when the composer's dressing asks for them,
engine/formats/scene3d/dressing.py): two pleated panels at each window, hung from a rail above it, falling to the
floor, framing the window without closing it, so the daylight still comes in.

    panel(width, height, folds, depth) -> (vertices, faces)    pure: a pleated sheet in its own XZ plane, y the pleat
    curtains(ctx, params, collection, walls) -> [object names]
"""

from __future__ import annotations

import math
import os

PANEL_WIDTH = 0.55           # metres of each panel, gathered
RAIL_ABOVE = 0.22            # the rail above the window's top
FOLD_DEPTH = 0.035


def panel(width: float, height: float, folds: int = 5, depth: float = FOLD_DEPTH, cols_per_fold: int = 8,
          rows: int = 6) -> tuple[list, list]:
    """A pleated curtain: x across (0..width), z down from the rail (0..-height), y the pleats, a little deeper at
    the hem where the cloth falls free."""
    cols = max(2, folds * cols_per_fold)
    verts, faces = [], []
    for r in range(rows + 1):
        t = r / rows
        z = -height * t
        amp = depth * (0.7 + 0.5 * t)
        for c in range(cols + 1):
            u = c / cols
            verts.append((width * u, amp * math.sin(2 * math.pi * folds * u), z))
    for r in range(rows):
        for c in range(cols):
            i = r * (cols + 1) + c
            faces.append((i, i + 1, i + cols + 2, i + cols + 1))
    return verts, faces


def curtains(ctx, params: dict, collection, walls) -> list[str]:
    """Two panels at every window of the room; [] when the dressing asked for none."""
    import bpy

    from . import materials

    wanted = params.get("curtains") or {}
    if not wanted:
        return []
    engine = str((ctx.results.get("_render") or {}).get("engine", "eevee"))
    root = os.path.join(ctx.assets_dir, "polyhaven") if ctx.assets_dir else ""
    material = materials.get("fabric", tuple(wanted.get("color") or (0.85, 0.8, 0.7)), {"thin": True, "petal": True},
                             engine, wanted.get("texture"), root)
    x0, y0, x1, y1 = walls
    made = []
    for index, window in enumerate(params.get("windows") or []):
        cx, cy, cz = window["centre"]
        w, h = window["size"]
        rail = min(float((params.get("stage") or {}).get("ceiling") or 2.7) - 0.05, cz + h / 2 + RAIL_ABOVE)
        height = rail - 0.02
        verts, faces = panel(PANEL_WIDTH, height)
        for side in (-1, 1):
            edge = (w / 2 + PANEL_WIDTH * 0.7) * side           # the panel overlaps the window's edge a little
            start = edge - PANEL_WIDTH / 2
            if window["wall"] == "left":                       # panels in the YZ plane, a little into the room
                placed = [(x0 + 0.07 + y, cy + start + x, rail + z) for x, y, z in verts]
            else:                                              # the back wall: the XZ plane
                placed = [(cx + start + x, y1 - 0.07 - y, rail + z) for x, y, z in verts]
            mesh = bpy.data.meshes.new(f"Curtain {index}.{side}")
            mesh.from_pydata(placed, [], faces)
            mesh.update()
            mesh.shade_smooth()
            mesh.materials.append(material)
            obj = bpy.data.objects.new(f"Curtain {index}.{side}", mesh)
            collection.objects.link(obj)
            made.append(obj.name)
    return made
