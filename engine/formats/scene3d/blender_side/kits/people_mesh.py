"""
Mesh helpers for the people (pure Python, fed with plain lists read from bpy): garment parts and the bib's place.

A MakeHuman garment (a tee and jeans, a top and tights) is one mesh made of separate loose parts. We colour the top
and the bottom with two of our own materials, so each polygon is labelled by the loose part it belongs to and that
part's height: above the waist = top (slot 0), below = bottom (slot 1).
"""

from __future__ import annotations


def loose_parts(polygons: list[list[int]], vertex_count: int) -> list[int]:
    """The loose-part id of every polygon (polygons sharing a vertex are in the same part); union-find."""
    parent = list(range(vertex_count))

    def root(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for poly in polygons:
        first = root(poly[0])
        for v in poly[1:]:
            other = root(v)
            if other != first:
                parent[other] = first
    ids: dict[int, int] = {}
    return [ids.setdefault(root(poly[0]), len(ids)) for poly in polygons]


def top_bottom_slots(polygons: list[list[int]], vertices: list[tuple[float, float, float]], waist_z: float) -> list[int]:
    """0 for polygons of parts whose centre is above waist_z (the top), 1 for the others (the bottom).

    A garment in one single part (a dress, overalls) gets its polygons split by their own height instead."""
    parts = loose_parts(polygons, len(vertices))
    sums: dict[int, list[float]] = {}
    for poly, part in zip(polygons, parts):
        z = sum(vertices[v][2] for v in poly) / len(poly)
        entry = sums.setdefault(part, [0.0, 0.0])
        entry[0] += z
        entry[1] += 1.0
    if len(sums) == 1:
        return [0 if sum(vertices[v][2] for v in poly) / len(poly) > waist_z else 1 for poly in polygons]
    centre = {part: total / count for part, (total, count) in sums.items()}
    return [0 if centre[part] > waist_z else 1 for part in parts]


def chest_front(vertices: list[tuple[float, float, float]], slots: list[int] | None, polygons: list[list[int]] | None,
                z_low: float, z_high: float, half_width: float = 0.07) -> tuple[float, float, float] | None:
    """The middle of the chest's front surface (the character faces -Y): where a race bib goes.

    Only top-garment vertices (slot 0) between z_low and z_high within half_width of the middle count."""
    allowed = None
    if slots is not None and polygons is not None:
        allowed = {v for poly, slot in zip(polygons, slots) if slot == 0 for v in poly}
    picked = [p for i, p in enumerate(vertices)
              if (allowed is None or i in allowed) and z_low <= p[2] <= z_high and abs(p[0]) <= half_width]
    if not picked:
        return None
    front = min(p[1] for p in picked)
    return (0.0, front, (z_low + z_high) / 2.0)
