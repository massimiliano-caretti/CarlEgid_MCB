"""
The generic checks and fixes of an object built by code the model wrote (TODO_LIST OBJ-1). Pure Python (no bpy):
object_job.py runs it inside Blender on the meshes the code made, the tests run it on plain numbers.

    finish(parts, size, materials) -> (result, problems)

parts: [{"name", "material", "color", "smooth", "verts": [[x, y, z]], "faces": [[i, ...]]}] in metres, as built.
size: the code's own SIZE (length along +X, depth Y, height Z). The same checks for any object, never one kind:

  sound       finite numbers, faces that point at real vertices, at least one face
  budget      at most MAX_TRIANGLES triangles and MAX_VERTICES vertices
  manifold    no "disaster": at most MAX_FIN_SHARE of the edges shared by more than two faces, at most
              MAX_FLAT_SHARE of the faces with no area; a closed part turned inside out is turned back (a fix)
  axes        the mesh's extents matched to SIZE: built lying down (Y up, the glTF habit) or turned a quarter (front
              towards -Y, Blender's front view) is turned back to Z up and front +X when that matches SIZE clearly
              better (a fix); a turn is weighed only when the two axes it swaps are asked at sizes at least
              MAX_STRETCH apart (closer than that, a turned shape cannot be told from proportions a little off,
              and the code's own front is kept: measured 2026-12-18, a teapot asked 0.15 x 0.2 m with its spout
              built at +X was turned away from it); a half turn (front towards -X) cannot be told from the extents
              and is not guessed
  size        proportions within MAX_STRETCH of SIZE on every axis: fitted to SIZE exactly; beyond it the shape
              wins (a fix, said with both sizes): scaled as a whole to fit inside SIZE (touching it on one side,
              larger on none), its proportions kept, never stretched out of shape; built at another scale (centimetres) is scaled (a fix)
  origin      the bottom centre at (0, 0, 0)

result: {"size" (as made: SIZE, or the whole-scaled shape), "parts", "stats", "fixes"}; each part in a canonical
form: coordinates rounded to 0.01 mm, vertices sorted (exact duplicates welded), each face starting at its lowest
vertex, faces sorted. Measured 2026-12-18: Blender's own vertex and face order changed between two runs of the same
code (a UV sphere's), so the same meshes in any order give the same bytes;
problems: [] when the object may be used, else why not (the engine asks the model once more with them, then falls
back to an honest placeholder).
"""

from __future__ import annotations

import math

MAX_TRIANGLES, MAX_VERTICES = 40000, 30000
MAX_FIN_SHARE = 0.02             # edges shared by more than two faces
MAX_FLAT_SHARE = 0.20            # faces with no area
MAX_STRETCH = 1.5                # largest disagreement between the shape's proportions and SIZE, per axis
TURN_GAIN = math.log(1.3)        # a turn is taken only when it matches SIZE at least this much better
SCALE_NOTE = (0.8, 1.25)         # outside this the object was built at another scale: said as a fix
DIGITS = 5                       # 0.01 mm

# (name, the turn as a function of a point, the two axes it swaps): what each turn undoes
TURNS = (("as built", lambda x, y, z: (x, y, z), ()),
         ("turned a quarter about Z: its front faced -Y", lambda x, y, z: (-y, x, z), (0, 1)),
         ("stood up: it was built with Y up", lambda x, y, z: (x, -z, y), (1, 2)),
         ("turned a quarter about Y: it was built along Z", lambda x, y, z: (-z, y, x), (0, 2)))


def _bounds(points) -> tuple[list[float], list[float]]:
    low = [min(p[i] for p in points) for i in range(3)]
    high = [max(p[i] for p in points) for i in range(3)]
    return low, high


def _area2(verts, face) -> float:
    """Twice the face's area (a fan from its first corner)."""
    a = verts[face[0]]
    total = [0.0, 0.0, 0.0]
    for i in range(1, len(face) - 1):
        b, c = verts[face[i]], verts[face[i + 1]]
        u = (b[0] - a[0], b[1] - a[1], b[2] - a[2])
        v = (c[0] - a[0], c[1] - a[1], c[2] - a[2])
        total[0] += u[1] * v[2] - u[2] * v[1]
        total[1] += u[2] * v[0] - u[0] * v[2]
        total[2] += u[0] * v[1] - u[1] * v[0]
    return math.sqrt(sum(t * t for t in total))


def _edges(faces) -> dict[tuple[int, int], int]:
    found: dict[tuple[int, int], int] = {}
    for face in faces:
        for i, a in enumerate(face):
            b = face[(i + 1) % len(face)]
            key = (a, b) if a < b else (b, a)
            found[key] = found.get(key, 0) + 1
    return found


def _volume(verts, faces) -> float:
    total = 0.0
    for face in faces:
        a = verts[face[0]]
        for i in range(1, len(face) - 1):
            b, c = verts[face[i]], verts[face[i + 1]]
            total += (a[0] * (b[1] * c[2] - b[2] * c[1]) - a[1] * (b[0] * c[2] - b[2] * c[0])
                      + a[2] * (b[0] * c[1] - b[1] * c[0])) / 6.0
    return total


def _sound(parts) -> list[str]:
    problems = []
    for part in parts:
        verts, faces = part["verts"], part["faces"]
        if not all(len(v) == 3 and all(math.isfinite(c) for c in v) for v in verts):
            problems.append(f"part {part['name']!r} has coordinates that are not finite numbers")
        if not all(len(f) >= 3 and all(0 <= i < len(verts) for i in f) for f in faces):
            problems.append(f"part {part['name']!r} has faces pointing at missing vertices")
    if not any(part["faces"] for part in parts):
        problems.append("the code made no mesh with faces (nothing to show)")
    return problems


def _spread(extent, size) -> float:
    """How much the per-axis scale factors disagree (log): 0 = the same proportions as SIZE."""
    logs = [math.log(s / max(e, 1e-9)) for e, s in zip(extent, size)]
    return max(logs) - min(logs)


def _turn(parts, size) -> tuple[str, object]:
    """The turn that matches SIZE best, the one as built unless another is clearly better."""
    points = [p for part in parts for p in part["verts"]]
    best = None
    for name, turn, swapped in TURNS:
        if swapped and abs(math.log(size[swapped[0]] / size[swapped[1]])) < math.log(MAX_STRETCH) - 1e-9:
            continue                                    # asked too alike to tell a turn from proportions
        moved = [turn(*p) for p in points]
        low, high = _bounds(moved)
        spread = _spread([h - lo for lo, h in zip(low, high)], size)
        if best is None or spread < best[0] - TURN_GAIN:
            best = (spread, name, turn)
    return best[1], best[2]


def _clean(value: float) -> float:
    return round(value, DIGITS) + 0.0              # -0.0 written as 0.0: the same bytes


def _canonical(points: list[tuple], faces) -> tuple[list[list[float]], list[list[int]]]:
    """The same mesh whatever order it was made in (module docstring)."""
    order = sorted(set(points))
    index = {point: number for number, point in enumerate(order)}
    out = []
    for face in faces:
        ring = [index[points[i]] for i in face]
        ring = [v for k, v in enumerate(ring) if v != ring[k - 1]]           # a welded edge closes up
        if len(set(ring)) < 3:
            continue
        start = ring.index(min(ring))
        out.append(ring[start:] + ring[:start])
    return [list(point) for point in order], sorted(out)


def finish(parts: list[dict], size, materials=()) -> tuple[dict, list[str]]:
    """The object checked and fitted (module docstring): (result, problems)."""
    size = tuple(float(v) for v in size)
    parts = [dict(part, verts=[tuple(map(float, v)) for v in part.get("verts") or ()],
                  faces=[tuple(int(i) for i in f) for f in part.get("faces") or ()]) for part in parts]
    parts = [part for part in parts if part["verts"] and part["faces"]]
    problems = _sound(parts) if parts else ["the code made no mesh with faces (nothing to show)"]
    if problems:
        return {}, problems
    fixes: list[str] = []
    verts = sum(len(part["verts"]) for part in parts)
    tris = sum(len(f) - 2 for part in parts for f in part["faces"])
    edges = [_edges(part["faces"]) for part in parts]
    fins = sum(1 for found in edges for count in found.values() if count > 2)
    flat = sum(1 for part in parts for f in part["faces"] if _area2(part["verts"], f) < 1e-12)
    faces = sum(len(part["faces"]) for part in parts)
    total_edges = sum(len(found) for found in edges)
    if tris > MAX_TRIANGLES:
        problems.append(f"{tris} triangles, over the budget of {MAX_TRIANGLES}: use fewer segments")
    if verts > MAX_VERTICES:
        problems.append(f"{verts} vertices, over the budget of {MAX_VERTICES}")
    if fins > MAX_FIN_SHARE * total_edges:
        problems.append(f"{fins} of {total_edges} edges are shared by more than two faces (overlapping geometry)")
    if flat > MAX_FLAT_SHARE * faces:
        problems.append(f"{flat} of {faces} faces have no area (collapsed geometry)")
    for part, found in zip(parts, edges):
        if all(count == 2 for count in found.values()) and _volume(part["verts"], part["faces"]) < 0:
            part["faces"] = [tuple(reversed(f)) for f in part["faces"]]
            fixes.append(f"part {part['name']!r} was inside out: its faces turned outwards")
    name, turn = _turn(parts, size)
    if name != TURNS[0][0]:
        fixes.append(name)
        for part in parts:
            part["verts"] = [turn(*p) for p in part["verts"]]
    low, high = _bounds([p for part in parts for p in part["verts"]])
    extent = [max(h - lo, 1e-9) for lo, h in zip(low, high)]
    factors = [s / e for s, e in zip(size, extent)]
    overall = math.exp(sum(math.log(f) for f in factors) / 3)
    if _spread(extent, size) > math.log(MAX_STRETCH):
        inside = min(factors)
        made = tuple(e * inside for e in extent)
        fixes.append("its proportions differ from the size asked ({:.3g} x {:.3g} x {:.3g} m): scaled as a whole to "
                     "{:.3g} x {:.3g} x {:.3g} m, its shape kept".format(*size, *made))
        factors, size = [inside] * 3, made
    if not SCALE_NOTE[0] <= overall <= SCALE_NOTE[1]:
        fixes.append(f"built at {1 / overall:.3g} times its declared size: scaled to SIZE")
    centre = ((low[0] + high[0]) / 2, (low[1] + high[1]) / 2, low[2])
    if max(abs(c) for c in centre) > 1e-3 * max(size):
        fixes.append("moved so its origin is at the bottom centre")
    shaped = []
    for part in parts:
        points, faces = _canonical([tuple(_clean((p[i] - centre[i]) * factors[i]) for i in range(3))
                                    for p in part["verts"]], part["faces"])
        colour = part.get("color")
        colour = [_clean(min(1.0, max(0.0, float(c)))) for c in list(colour)[:3]] if colour and len(
            list(colour)) >= 3 else None
        material = str(part.get("material") or "")
        shaped.append({"name": str(part["name"])[:60], "material": material if material in materials else "",
                       "color": colour, "smooth": bool(part.get("smooth")), "verts": points, "faces": faces})
    stats = {"triangles": tris, "vertices": verts, "parts": len(parts), "fin_edges": fins, "flat_faces": flat,
             "extent_before_fit": [_clean(e) for e in extent]}
    return {"size": [_clean(s) for s in size], "parts": shaped, "stats": stats, "fixes": fixes}, problems
