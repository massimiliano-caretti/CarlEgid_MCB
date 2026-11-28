"""
Triangle meshes and their statistics.

A Model is a list of Parts (name, vertices N x 3, triangles M x 3 indices, optional RGBA colour) with the length
unit of the file ("mm", "m", "in"... or "" when the format does not say) and the up axis ("Z" for printing formats,
"Y" for OBJ and glTF).

Topology works on WELDED vertices (STL repeats every vertex for each triangle): coordinates are quantised to a
tolerance relative to the size of the part, equal keys become one vertex. Then every triangle edge is counted:
  - watertight  every undirected edge is shared by exactly two triangles (closed surface)
  - manifold    no edge is shared by more than two triangles
  - oriented    every directed edge appears once (the two triangles of an edge run it in opposite directions)
Volume (divergence theorem: sum of signed tetrahedra) is meaningful only for watertight parts; a negative value
means the normals point inwards. Degenerate triangles: repeated vertices or an area below a tolerance.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

MAX_TRIANGLES = 20_000_000              # triangles one file may give (all its parts): memory, not machine
WELD_RELATIVE_TOLERANCE = 1e-7          # of the part's bounding-box diagonal
DEGENERATE_RELATIVE_AREA = 1e-12        # of the squared diagonal


@dataclass
class Part:
    name: str
    vertices: np.ndarray                                 # (N, 3) float64
    faces: np.ndarray                                    # (M, 3) int64
    color: tuple[float, float, float, float] | None = None
    material: str = ""

    @property
    def triangle_count(self) -> int:
        return int(len(self.faces))


@dataclass
class Model:
    parts: list[Part] = field(default_factory=list)
    units: str = ""                                      # mm | cm | m | in | ft | um | "" (unknown)
    up_axis: str = "Z"
    source_format: str = ""
    notes: list[str] = field(default_factory=list)
    info: dict = field(default_factory=dict)             # format-specific facts (generator, materials, nodes...)

    def triangles(self) -> np.ndarray:
        """All triangles as (T, 3, 3) coordinates."""
        chunks = [p.vertices[p.faces] for p in self.parts if len(p.faces)]
        return np.concatenate(chunks) if chunks else np.zeros((0, 3, 3))


def as_part(name: str, vertices, faces, color=None, material: str = "") -> Part:
    vertices = np.asarray(vertices, dtype=np.float64).reshape(-1, 3)
    faces = np.asarray(faces, dtype=np.int64).reshape(-1, 3)
    if len(faces) and (faces.min() < 0 or faces.max() >= len(vertices)):
        valid = (faces >= 0).all(axis=1) & (faces < len(vertices)).all(axis=1)
        faces = faces[valid]
    finite = np.isfinite(vertices).all(axis=1)
    if len(faces) and not finite.all():                  # "inf" / "nan" coordinates: their triangles are dropped
        faces = faces[finite[faces].all(axis=1)]
    return Part(name, vertices, faces, color, material)


# --------------------------------------------------------------------------- #
# Statistics
# --------------------------------------------------------------------------- #

def weld(vertices: np.ndarray, faces: np.ndarray, tolerance: float | None = None) -> tuple[np.ndarray, np.ndarray]:
    """Vertices merged when they coincide within tolerance; the faces re-indexed."""
    if not len(vertices):
        return vertices, faces
    if tolerance is None:
        diagonal = float(np.linalg.norm(vertices.max(axis=0) - vertices.min(axis=0))) or 1.0
        tolerance = diagonal * WELD_RELATIVE_TOLERANCE
    keys = np.round(vertices / tolerance).astype(np.int64)
    unique, inverse = np.unique(keys, axis=0, return_inverse=True)
    inverse = inverse.reshape(-1)
    merged = np.zeros((len(unique), 3))
    np.add.at(merged, inverse, vertices)
    counts = np.bincount(inverse, minlength=len(unique)).reshape(-1, 1)
    return merged / counts, inverse[faces]


def triangle_areas_normals(triangles: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    cross = np.cross(triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0])
    length = np.linalg.norm(cross, axis=1)
    normals = np.divide(cross, length[:, None], out=np.zeros_like(cross), where=length[:, None] > 0)
    return length / 2.0, normals


@dataclass
class PartStats:
    name: str
    vertices: int
    triangles: int
    bbox_min: tuple[float, float, float]
    bbox_max: tuple[float, float, float]
    area: float
    volume: float | None                 # None when the part is not watertight
    watertight: bool
    manifold: bool
    oriented: bool
    boundary_edges: int
    nonmanifold_edges: int
    degenerate: int
    inverted: bool = False               # closed but with the normals pointing inwards

    @property
    def size(self) -> tuple[float, float, float]:
        return tuple(float(b - a) for a, b in zip(self.bbox_min, self.bbox_max))


def part_stats(part: Part) -> PartStats:
    vertices, faces = part.vertices, part.faces
    if not len(faces):
        zero = (0.0, 0.0, 0.0)
        return PartStats(part.name, len(vertices), 0, zero, zero, 0.0, None, False, True, True, 0, 0, 0)
    used_index = np.unique(faces)
    used = vertices[used_index]
    bbox_min, bbox_max = used.min(axis=0), used.max(axis=0)
    # only the vertices the triangles use are welded: an unused stray vertex (far away, or "inf") would otherwise set
    # the welding tolerance and merge the whole part into one point
    welded, wfaces = weld(used, np.searchsorted(used_index, faces))
    repeated = (wfaces[:, 0] == wfaces[:, 1]) | (wfaces[:, 1] == wfaces[:, 2]) | (wfaces[:, 0] == wfaces[:, 2])
    triangles = welded[wfaces]
    areas, _ = triangle_areas_normals(triangles)
    diagonal = float(np.linalg.norm(bbox_max - bbox_min)) or 1.0
    degenerate = repeated | (areas <= diagonal * diagonal * DEGENERATE_RELATIVE_AREA)
    good = wfaces[~repeated]
    directed = np.concatenate([good[:, [0, 1]], good[:, [1, 2]], good[:, [2, 0]]])
    undirected = np.sort(directed, axis=1)
    if len(undirected):
        count = np.int64(len(welded))               # an edge (a, b) as the single key a * count + b: 1-D unique
        _, edge_counts = np.unique(undirected[:, 0] * count + undirected[:, 1], return_counts=True)
        _, directed_counts = np.unique(directed[:, 0] * count + directed[:, 1], return_counts=True)
    else:
        edge_counts = directed_counts = np.zeros(0, dtype=np.int64)
    boundary = int((edge_counts == 1).sum())
    nonmanifold = int((edge_counts > 2).sum())
    watertight = bool(len(edge_counts)) and boundary == 0 and nonmanifold == 0
    oriented = bool((directed_counts == 1).all()) if len(directed_counts) else True
    volume = None
    inverted = False
    if watertight:
        tri = welded[good]
        signed = float(np.einsum("ij,ij->i", tri[:, 0], np.cross(tri[:, 1], tri[:, 2])).sum() / 6.0)
        inverted = signed < 0 and oriented
        volume = abs(signed)
    return PartStats(part.name, int(len(np.unique(wfaces))), int(len(faces)), tuple(map(float, bbox_min)),
                     tuple(map(float, bbox_max)), float(areas.sum()), volume, watertight, nonmanifold == 0, oriented,
                     boundary, nonmanifold, int(degenerate.sum()), inverted)


def model_bounds(model: Model) -> tuple[np.ndarray, np.ndarray] | None:
    points = [p.vertices[np.unique(p.faces)] for p in model.parts if len(p.faces)]
    if not points:
        return None
    stacked = np.concatenate(points)
    return stacked.min(axis=0), stacked.max(axis=0)


def overhang_share(triangles: np.ndarray, angle_deg: float = 45.0, bed_z: float | None = None) -> float:
    """
    Share of the surface facing down more steeply than angle_deg from the vertical (it needs supports when printed),
    the faces lying on the bed (z = bed_z) excluded.
    """
    if not len(triangles):
        return 0.0
    areas, normals = triangle_areas_normals(triangles)
    total = float(areas.sum()) or 1.0
    steep = normals[:, 2] < -np.cos(np.radians(90.0 - angle_deg)) + 1e-9
    if bed_z is not None:
        height = float(triangles[:, :, 2].max() - triangles[:, :, 2].min()) or 1.0
        on_bed = np.abs(triangles[:, :, 2].max(axis=1) - bed_z) <= height * 1e-6
        steep &= ~on_bed
    return float(areas[steep].sum() / total)


# --------------------------------------------------------------------------- #
# Text
# --------------------------------------------------------------------------- #

def fmt_number(value: float) -> str:
    if value == 0:
        return "0"
    magnitude = abs(value)
    if magnitude >= 1000:
        return f"{value:,.0f}"
    if magnitude >= 10:
        return f"{value:.1f}".removesuffix(".0")
    if magnitude >= 0.01:
        return f"{value:.3f}".rstrip("0").rstrip(".")
    return f"{value:.3g}"


def stats_text(model: Model, max_parts: int = 30) -> str:
    """Readable statistics of a model: totals, bounding box with units, then one line per part."""
    unit = model.units or "units"
    stats = [part_stats(p) for p in model.parts]
    lines = []
    total_vertices = sum(s.vertices for s in stats)
    total_triangles = sum(s.triangles for s in stats)
    lines.append(f"Parts: {len(stats)} | vertices: {total_vertices:,} | triangles: {total_triangles:,}"
                 + (f" | units: {model.units}" if model.units else " | units: not stated by the format"))
    bounds = model_bounds(model)
    if bounds is not None:
        low, high = bounds
        size = high - low
        lines.append(f"Bounding box: {fmt_number(size[0])} x {fmt_number(size[1])} x {fmt_number(size[2])} {unit} "
                     f"(from {', '.join(fmt_number(v) for v in low)} to {', '.join(fmt_number(v) for v in high)}; "
                     f"up axis {model.up_axis})")
    if stats:
        closed = [s for s in stats if s.watertight]
        area = sum(s.area for s in stats)
        line = f"Surface area: {fmt_number(area)} {unit}^2"
        if closed:
            line += f" | volume of the closed parts: {fmt_number(sum(s.volume or 0 for s in closed))} {unit}^3"
            if unit == "mm":
                line += f" ({fmt_number(sum(s.volume or 0 for s in closed) / 1000)} cm^3)"
        lines.append(line)
        lines.append(f"Watertight parts: {len(closed)} of {len(stats)} | degenerate triangles: {sum(s.degenerate for s in stats)}")
    for s in stats[:max_parts]:
        flags = ["watertight" if s.watertight else f"OPEN ({s.boundary_edges} boundary edges)"]
        if not s.manifold:
            flags.append(f"non-manifold ({s.nonmanifold_edges} edges)")
        if s.watertight and not s.oriented:
            flags.append("inconsistent normals")
        if s.inverted:
            flags.append("normals inverted")
        if s.degenerate:
            flags.append(f"{s.degenerate} degenerate")
        size = " x ".join(fmt_number(v) for v in s.size)
        volume = f", volume {fmt_number(s.volume)} {unit}^3" if s.volume is not None else ""
        lines.append(f"- {s.name or 'part'}: {s.triangles:,} triangles, {size} {unit}{volume}; {', '.join(flags)}")
    if len(stats) > max_parts:
        lines.append(f"... and {len(stats) - max_parts} more parts")
    return "\n".join(lines)
