"""
The Wavefront OBJ models a .sh3d carries for its pieces (and their MTL materials), read from bytes in memory: never
written to disk, never followed outside the model's own folder of the archive. Only what the 3D view needs is kept:
vertex positions, the faces of each material (fanned into triangles), the diffuse colour of each material (Kd and the
opacity d / Tr) and the name of its diffuse texture (map_Kd), whose mean colour stands in for the picture.
"""

from __future__ import annotations

import io
import posixpath
from dataclasses import dataclass, field

import numpy as np

DEFAULT_RGBA = (0.8, 0.8, 0.8, 1.0)
MAX_TEXTURE_BYTES = 16 * 1024 * 1024
MAX_TEXTURE_PIXELS = 40_000_000


class ObjError(ValueError):
    """An OBJ model that cannot be used (the text says why)."""


@dataclass
class Material:
    rgba: tuple[float, float, float, float] = DEFAULT_RGBA
    texture: str = ""                      # map_Kd, relative to the MTL


@dataclass
class ObjModel:
    vertices: np.ndarray                                   # (N, 3) float64, the model's own frame (Y up)
    groups: list[tuple[str, np.ndarray]] = field(default_factory=list)  # (material name, faces (M, 3) int64)
    libraries: list[str] = field(default_factory=list)     # mtllib names, relative to the OBJ

    @property
    def triangle_count(self) -> int:
        return int(sum(len(faces) for _, faces in self.groups))


def parse_obj(data: bytes, max_triangles: int) -> ObjModel:
    """The vertices and the per-material triangles of an OBJ (ObjError beyond max_triangles or without faces)."""
    vertex_rows: list[str] = []
    faces: dict[str, list[list[int]]] = {}
    material = ""
    libraries: list[str] = []
    polygons: list[tuple[str, list[int]]] = []
    total = 0
    for raw in data.decode("utf-8", errors="replace").splitlines():
        line = raw.strip()
        if not line or line[0] == "#":
            continue
        head = line[:2]
        if head == "v " or head == "v\t":
            vertex_rows.append(line)
        elif head == "f " or head == "f\t":
            words = line.split()[1:]
            try:
                indices = [int(word.split("/", 1)[0]) for word in words]
            except ValueError:
                continue
            count = len(vertex_rows)
            indices = [index - 1 if index > 0 else count + index for index in indices]
            if len(indices) < 3:
                continue
            total += len(indices) - 2
            if total > max_triangles:
                raise ObjError(f"more than {max_triangles:,} triangles")
            if len(indices) > 4:                       # maybe concave: ear clipping once the vertices are known
                polygons.append((material, indices))
                continue
            bucket = faces.setdefault(material, [])
            first = indices[0]
            bucket.extend([first, indices[k], indices[k + 1]] for k in range(1, len(indices) - 1))
        elif line.startswith("usemtl"):
            material = line[6:].strip()
        elif line.startswith("mtllib"):
            libraries.extend(line[6:].split())
    if not vertex_rows:
        raise ObjError("no vertices")
    vertices = _vertex_array(vertex_rows)
    for name, indices in polygons:
        faces.setdefault(name, []).extend(triangulate(vertices, indices))
    groups = []
    for name, rows in faces.items():
        array = np.asarray(rows, dtype=np.int64).reshape(-1, 3)
        array = array[((array >= 0) & (array < len(vertices))).all(axis=1)]
        if len(array):
            groups.append((name, array))
    if not groups:
        raise ObjError("no faces")
    return ObjModel(vertices, groups, libraries)


def triangulate(vertices: np.ndarray, indices: list[int]) -> list[list[int]]:
    """
    A polygon face of five or more corners in triangles: ear clipping in the plane it mostly faces (Newell normal),
    so a concave face (a door frame's outline) is not filled across its notch; a fan when it cannot be clipped.
    """
    from engine.formats.mesh3d.primitives import ShapeError, triangulate_polygon

    fan = [[indices[0], indices[k], indices[k + 1]] for k in range(1, len(indices) - 1)]
    if any(not 0 <= index < len(vertices) for index in indices) or len(set(indices)) != len(indices):
        return fan
    points = vertices[indices]
    following = np.roll(points, -1, axis=0)
    normal = np.array([np.sum((points[:, 1] - following[:, 1]) * (points[:, 2] + following[:, 2])),
                       np.sum((points[:, 2] - following[:, 2]) * (points[:, 0] + following[:, 0])),
                       np.sum((points[:, 0] - following[:, 0]) * (points[:, 1] + following[:, 1]))])
    axis = int(np.argmax(np.abs(normal)))
    if abs(normal[axis]) < 1e-12:
        return fan
    plane = points[:, [a for a in range(3) if a != axis]]
    if (normal[axis] < 0) != (axis == 1):            # the dropped axis decides the handedness of the projection
        plane = plane[::-1]
        order = indices[::-1]
    else:
        order = indices
    try:
        return [[order[a], order[b], order[c]] for a, b, c in triangulate_polygon(plane)]
    except ShapeError:
        return fan


def _vertex_array(rows: list[str]) -> np.ndarray:
    """x y z of every 'v' line (a fourth w or vertex colours ignored; an unreadable line becomes the origin)."""
    out = np.zeros((len(rows), 3), dtype=np.float64)
    for index, row in enumerate(rows):
        words = row.split()
        try:
            out[index] = (float(words[1]), float(words[2]), float(words[3]))
        except (ValueError, IndexError):
            continue
    out[~np.isfinite(out).all(axis=1)] = 0.0
    return out


def parse_mtl(data: bytes) -> dict[str, Material]:
    """Material name -> diffuse colour, opacity and diffuse texture."""
    materials: dict[str, Material] = {}
    current: Material | None = None
    for raw in data.decode("utf-8", errors="replace").splitlines():
        words = raw.split()
        if not words:
            continue
        key = words[0]
        try:
            if key == "newmtl" and len(words) > 1:
                current = materials.setdefault(" ".join(words[1:]), Material())
            elif current is None:
                continue
            elif key == "Kd" and len(words) >= 4:
                current.rgba = (*(_unit(float(v)) for v in words[1:4]), current.rgba[3])
            elif key == "d" and len(words) >= 2:
                current.rgba = (*current.rgba[:3], _unit(float(words[-1])))
            elif key == "Tr" and len(words) >= 2:
                current.rgba = (*current.rgba[:3], _unit(1.0 - float(words[-1])))
            elif key == "map_Kd" and len(words) >= 2:
                current.texture = words[-1]                # the options (-s, -o ...) come before the name
        except ValueError:
            continue
    return materials


def _unit(value: float) -> float:
    return min(1.0, max(0.0, value)) if np.isfinite(value) else 1.0


def texture_colour(data: bytes) -> tuple[float, float, float] | None:
    """The mean colour of a texture picture (None when Pillow cannot read it or it is too large)."""
    if len(data) > MAX_TEXTURE_BYTES:
        return None
    try:
        from PIL import Image

        with Image.open(io.BytesIO(data)) as image:
            if image.width * image.height > MAX_TEXTURE_PIXELS:
                return None
            image.draft("RGB", (64, 64))                   # JPEG: decoded at a reduced size
            small = image.convert("RGB").resize((8, 8))
            pixels = np.asarray(small, dtype=np.float64).reshape(-1, 3) / 255.0
    except Exception:                                      # any unreadable picture: no colour, never an error
        return None
    return tuple(float(v) for v in pixels.mean(axis=0))


def relative_entry(base: str, reference: str) -> str | None:
    """
    The archive entry a model file names (an MTL, a texture), relative to the folder of the entry that names it;
    None when it would leave the archive (absolute, or climbing above its root with ..).
    """
    reference = reference.replace("\\", "/").strip()
    if not reference or reference.startswith("/") or ":" in reference.split("/", 1)[0]:
        return None
    joined = posixpath.normpath(posixpath.join(posixpath.dirname(base), reference))
    if joined.startswith("../") or joined == ".." or joined.startswith("/"):
        return None
    return joined
