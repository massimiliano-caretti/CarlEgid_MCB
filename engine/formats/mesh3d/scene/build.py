"""The scene model (Scene, ScenePart) and its building from the JSON parts: shapes, sizes, colours, rotations."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

import numpy as np

from engine.formats.mesh3d import primitives as prim, scene_input
from engine.formats.mesh3d.mesh import Model, Part
from engine.formats.mesh3d.readers import parse_color


SHAPES = ("box", "cylinder", "cone", "sphere", "ellipsoid", "torus", "capsule", "extrude", "revolve", "wall", "roof")
MAX_OPENINGS = 50
MAX_PARTS = 200
MAX_DIMENSION_MM = 10_000.0
MAX_OUTLINE_POINTS = 512          # extrude polygon / revolve profile points (ear clipping is cubic in the worst case)
COLOR_NAMES = {
    "red": "#d63c32", "green": "#3fa34d", "blue": "#2f6fd0", "yellow": "#f2c12e", "orange": "#ef8a2b",
    "purple": "#8e5bb8", "violet": "#8e5bb8", "pink": "#ef8fb4", "brown": "#8a5a35", "black": "#222222",
    "white": "#f4f4f4", "gray": "#8c8c8c", "grey": "#8c8c8c", "skin": "#f1c7a1", "beige": "#e8d6b5",
    "gold": "#d4a72c", "silver": "#c0c4c8", "cyan": "#2bb7c9", "magenta": "#c93ca0", "navy": "#24386b",
    "rosso": "#d63c32", "verde": "#3fa34d", "blu": "#2f6fd0", "giallo": "#f2c12e", "arancione": "#ef8a2b",
    "viola": "#8e5bb8", "rosa": "#ef8fb4", "marrone": "#8a5a35", "nero": "#222222", "bianco": "#f4f4f4",
    "grigio": "#8c8c8c", "pelle": "#f1c7a1", "oro": "#d4a72c", "argento": "#c0c4c8",
}


class SceneError(ValueError):
    """The scene cannot be built (the text says which part and why)."""


@dataclass
class ScenePart:
    name: str
    shape: str
    params: dict
    position: np.ndarray
    rotation: np.ndarray                      # degrees, XYZ
    color: tuple[float, float, float, float]
    local_vertices: np.ndarray                # centred, before the rotation
    faces: np.ndarray
    thickness: float                          # smallest dimension of the shape (thin-feature check)
    vertices: np.ndarray = field(default=None)   # world coordinates (rotation + position)


@dataclass
class Scene:
    name: str
    parts: list[ScenePart]

    def model(self, offset=(0.0, 0.0, 0.0)) -> Model:
        shift = np.asarray(offset, dtype=np.float64)
        return Model([Part(p.name, p.vertices + shift, p.faces, p.color) for p in self.parts], units="mm", up_axis="Z",
                     source_format="scene")

    def bounds(self) -> tuple[np.ndarray, np.ndarray]:
        stacked = np.concatenate([p.vertices for p in self.parts])
        return stacked.min(axis=0), stacked.max(axis=0)


def rotation_matrix(degrees) -> np.ndarray:
    rx, ry, rz = np.radians(np.asarray(degrees, dtype=np.float64))
    x = np.array([[1, 0, 0], [0, np.cos(rx), -np.sin(rx)], [0, np.sin(rx), np.cos(rx)]])
    y = np.array([[np.cos(ry), 0, np.sin(ry)], [0, 1, 0], [-np.sin(ry), 0, np.cos(ry)]])
    z = np.array([[np.cos(rz), -np.sin(rz), 0], [np.sin(rz), np.cos(rz), 0], [0, 0, 1]])
    return z @ y @ x


def _number(value, label: str, minimum: float = 1e-6) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise SceneError(f"{label} must be a number (got {value!r})") from None
    if not np.isfinite(number) or number < minimum or number > MAX_DIMENSION_MM:
        raise SceneError(f"{label} must be between {minimum:g} and {MAX_DIMENSION_MM:g} mm (got {value!r})")
    return number


def _vector(value, label: str, default=(0.0, 0.0, 0.0)) -> np.ndarray:
    if value is None:
        return np.array(default, dtype=np.float64)
    if isinstance(value, (int, float)):
        return np.array([float(value)] * 3)
    try:
        numbers = [float(v) for v in value]
    except (TypeError, ValueError):
        raise SceneError(f"{label} must be a list of 3 numbers (got {value!r})") from None
    numbers = (numbers + [0.0, 0.0, 0.0])[:3] if len(numbers) < 3 else numbers[:3]
    if not all(np.isfinite(numbers)) or any(abs(n) > MAX_DIMENSION_MM * 10 for n in numbers):
        raise SceneError(f"{label} out of range (got {value!r})")
    return np.array(numbers)


def resolve_color(value) -> tuple[float, float, float, float] | None:
    if isinstance(value, str) and value.strip().lower() in COLOR_NAMES:
        value = COLOR_NAMES[value.strip().lower()]
    return parse_color(value)


def _size(spec: dict, label: str) -> np.ndarray | None:
    if spec.get("size") is None:
        return None
    size = spec["size"]
    if isinstance(size, (int, float)):
        size = [size, size, size]
    vector = _vector(size, f"{label}: size")
    return np.array([_number(v, f"{label}: size") for v in vector])


def _radius(spec: dict, label: str, size: np.ndarray | None, default: float, key: str = "radius") -> float:
    if spec.get(key) is not None:
        return _number(spec[key], f"{label}: {key}")
    if key == "radius" and spec.get("diameter") is not None:
        return _number(spec["diameter"], f"{label}: diameter") / 2
    if size is not None:
        return float(min(size[0], size[1])) / 2
    return default


def build_shape(spec: dict, label: str, segments: int) -> tuple[np.ndarray, np.ndarray, float, dict]:
    """(local vertices, faces, thickness, resolved values) of one part."""
    shape = str(spec.get("shape") or spec.get("type") or "box").strip().lower()
    size = _size(spec, label)
    if shape in ("cube", "cuboid"):
        shape = "box"
    if shape == "box":
        dims = size if size is not None else np.array([10.0, 10.0, 10.0])
        vertices, faces = prim.box(*dims)
        return vertices, faces, float(dims.min()), {"shape": "box", "size": dims.tolist()}
    if shape == "cylinder":
        radius = _radius(spec, label, size, 5.0)
        height = _number(spec.get("height", size[2] if size is not None else 10.0), f"{label}: height")
        vertices, faces = prim.cylinder(radius, height, segments)
        vertices, xy = _stretch(vertices, size, radius)
        return vertices, faces, min(2 * radius * min(xy), height), {"shape": "cylinder", "radius": radius, "height": height, "xy": xy}
    if shape == "cone":
        radius = _radius(spec, label, size, 5.0)
        top = float(spec.get("radius_top") or 0.0)
        if top < 0 or top > MAX_DIMENSION_MM:
            raise SceneError(f"{label}: radius_top out of range")
        height = _number(spec.get("height", size[2] if size is not None else 10.0), f"{label}: height")
        vertices, faces = prim.cone(radius, height, top, segments)
        vertices, xy = _stretch(vertices, size, radius)
        return vertices, faces, min(2 * radius * min(xy), height), {"shape": "cone", "radius": radius, "radius_top": top,
                                                                     "height": height, "xy": xy}
    if shape in ("sphere", "ellipsoid"):
        if shape == "ellipsoid" and spec.get("radii") is not None:
            size = 2 * np.array([_number(v, f"{label}: radii") for v in _vector(spec["radii"], f"{label}: radii")])
        if size is None or (shape == "sphere" and spec.get("radius") is not None) or spec.get("diameter") is not None:
            radius = _radius(spec, label, None, 5.0)
            size = np.array([2 * radius] * 3)
        if np.allclose(size, size[0]):
            vertices, faces = prim.sphere(size[0] / 2, segments)
            return vertices, faces, float(size[0]), {"shape": "sphere", "radius": float(size[0] / 2)}
        vertices, faces = prim.ellipsoid(*size, segments)
        return vertices, faces, float(size.min()), {"shape": "ellipsoid", "size": size.tolist()}
    if shape == "torus":
        tube = _number(spec.get("tube", spec.get("minor_radius", size[2] / 2 if size is not None else 2.0)), f"{label}: tube")
        if spec.get("radius") is not None or spec.get("major_radius") is not None:
            major = _number(spec.get("radius", spec.get("major_radius")), f"{label}: radius")
        else:
            major = (float(min(size[0], size[1])) / 2 - tube) if size is not None else 8.0
        try:
            vertices, faces = prim.torus(major, tube, segments)
        except prim.ShapeError as exc:
            raise SceneError(f"{label}: {exc}") from None
        return vertices, faces, 2 * tube, {"shape": "torus", "radius": major, "tube": tube}
    if shape == "capsule":
        radius = _radius(spec, label, size, 4.0)
        height = _number(spec.get("height", size[2] if size is not None else 4 * radius), f"{label}: height")
        height = max(height, 2 * radius)
        vertices, faces = prim.capsule(radius, height, segments)
        vertices, xy = _stretch(vertices, size, radius)
        return vertices, faces, 2 * radius * min(xy), {"shape": "capsule", "radius": radius, "height": height, "xy": xy}
    if shape == "extrude":
        points = spec.get("points") or spec.get("polygon")
        if not isinstance(points, list) or not 3 <= len(points) <= MAX_OUTLINE_POINTS:
            raise SceneError(f"{label}: extrude needs 'points', a list of 3 to {MAX_OUTLINE_POINTS} [x, y] pairs")
        try:
            polygon = [(float(p[0]), float(p[1])) for p in points]
            height = _number(spec.get("height", size[2] if size is not None else 5.0), f"{label}: height")
            vertices, faces = prim.extrude(polygon, height)
        except (TypeError, ValueError, IndexError) as exc:
            raise SceneError(f"{label}: {exc}") from None
        footprint = vertices[:, :2].max(axis=0) - vertices[:, :2].min(axis=0)
        return vertices, faces, float(min(height, footprint.min())), {"shape": "extrude", "points": polygon, "height": height}
    if shape == "revolve":
        profile = spec.get("profile") or spec.get("points")
        if not isinstance(profile, list) or not 2 <= len(profile) <= MAX_OUTLINE_POINTS:
            raise SceneError(f"{label}: revolve needs 'profile', a list of 2 to {MAX_OUTLINE_POINTS} [radius, z] pairs")
        try:
            points = [(float(p[0]), float(p[1])) for p in profile]
            vertices, faces = prim.revolve(points, segments)
        except (TypeError, ValueError, IndexError) as exc:
            raise SceneError(f"{label}: {exc}") from None
        span = vertices.max(axis=0) - vertices.min(axis=0)
        return vertices, faces, float(min(span[0], span[2])), {"shape": "revolve", "profile": points}
    if shape == "wall":
        return _wall(spec, label, size)
    if shape == "roof":
        dims = size if size is not None else np.array([_number(spec.get("length", 100.0), f"{label}: length"),
                                                       _number(spec.get("width", 80.0), f"{label}: width"),
                                                       _number(spec.get("height", 30.0), f"{label}: height")])
        style = str(spec.get("style") or "gable").strip().lower()
        try:
            vertices, faces = prim.roof(*dims, style=style)
        except prim.ShapeError as exc:
            raise SceneError(f"{label}: {exc}") from None
        return vertices, faces, float(dims.min()), {"shape": "roof", "size": dims.tolist(), "style": style}
    raise SceneError(f"{label}: unknown shape {shape!r} (use one of: {', '.join(SHAPES)})")


def _wall(spec: dict, label: str, size: np.ndarray | None) -> tuple[np.ndarray, np.ndarray, float, dict]:
    """A wall with doors and windows (primitives.wall): sizes from length/height/thickness or size [x, y, z]."""
    length = _number(spec.get("length", size[0] if size is not None else 100.0), f"{label}: length")
    thickness = _number(spec.get("thickness", size[1] if size is not None else 3.0), f"{label}: thickness")
    height = _number(spec.get("height", size[2] if size is not None else 60.0), f"{label}: height")
    raw = spec.get("openings") or []
    if not isinstance(raw, list) or len(raw) > MAX_OPENINGS:
        raise SceneError(f"{label}: openings must be a list of at most {MAX_OPENINGS} "
                         "{offset, bottom, width, height} objects")
    openings = []
    for number, opening in enumerate(raw, 1):
        if not isinstance(opening, dict):
            raise SceneError(f"{label}: opening {number} must be an object {{offset, bottom, width, height}}")
        width = _number(opening.get("width"), f"{label}: opening {number} width")
        tall = _number(opening.get("height"), f"{label}: opening {number} height")
        if opening.get("offset") is None and opening.get("center") is not None:
            offset = _number(opening["center"], f"{label}: opening {number} center", 0.0) - width / 2
        else:
            offset = _number(opening.get("offset", 0.0), f"{label}: opening {number} offset", 0.0)
        bottom = _number(opening.get("bottom", 0.0), f"{label}: opening {number} bottom", 0.0)
        openings.append((offset, bottom, width, tall))
    try:
        vertices, faces = prim.wall(length, height, thickness, openings)
    except prim.ShapeError as exc:
        raise SceneError(f"{label}: {exc}") from None
    return vertices, faces, float(min(thickness, height, length)), {
        "shape": "wall", "size": [length, thickness, height],
        "openings": [{"offset": o, "bottom": b, "width": w, "height": h} for o, b, w, h in openings]}


def _stretch(vertices: np.ndarray, size: np.ndarray | None, radius: float) -> tuple[np.ndarray, list[float]]:
    """Round shapes given a size with different x and y: scaled into an elliptic section."""
    if size is None or np.isclose(size[0], size[1]):
        return vertices, [1.0, 1.0]
    factors = [float(size[0] / (2 * radius)), float(size[1] / (2 * radius))]
    return vertices * np.array([factors[0], factors[1], 1.0]), factors


def build_scene(data: dict | str, segments: int = prim.DEFAULT_SEGMENTS) -> Scene:
    if isinstance(data, str):
        try:
            data = scene_input.parsed(data)              # JSON, or the part list a small model writes as Python
        except ValueError as exc:
            raise SceneError(f"the scene is not valid JSON: {exc}") from None
    data = scene_input.as_scene(data)                # a bare part list: the scene's parts
    if not isinstance(data, dict):
        raise SceneError("the scene must be an object with a 'parts' list")
    specs = data.get("parts")
    if specs is None and data.get("shape"):
        specs = [data]
    if not isinstance(specs, list) or not specs:
        raise SceneError("the scene needs a non-empty 'parts' list")
    if len(specs) > MAX_PARTS:
        raise SceneError(f"too many parts ({len(specs)} > {MAX_PARTS})")
    parts: list[ScenePart] = []
    used: set[str] = set()
    for index, spec in enumerate(specs):
        if not isinstance(spec, dict):
            raise SceneError(f"part {index + 1} must be an object")
        spec = scene_input.flat(spec)                 # {"shape": {"type": "box", ...}}: flattened (scene_input.py)
        shape = str(spec.get("shape") or spec.get("type") or "box").lower()
        name = re.sub(r"[\x00-\x1f\x7f]+", " ", str(spec.get("name") or f"{shape} {index + 1}")).strip()[:60] \
            or f"part {index + 1}"                       # one line: OBJ / MTL / Blender names
        base, counter = name, 2
        while name in used:
            name, counter = f"{base} {counter}", counter + 1
        used.add(name)
        label = f"part '{name}'"
        vertices, faces, thickness, params = build_shape(spec, label, segments)
        position = _vector(spec.get("position") or spec.get("location"), f"{label}: position")
        rotation = _vector(spec.get("rotation"), f"{label}: rotation")
        color = resolve_color(spec.get("color") or spec.get("colour")) or _default_color(index)
        part = ScenePart(name, params["shape"], params, position, rotation, color, vertices, faces, thickness)
        part.vertices = vertices @ rotation_matrix(rotation).T + position
        parts.append(part)
    name = re.sub(r"[^\w\- ]+", "", str(data.get("name") or "model")).strip()[:60] or "model"
    return Scene(name, parts)


def _default_color(index: int) -> tuple[float, float, float, float]:
    from engine.formats.mesh3d.preview import PALETTE

    return (*PALETTE[index % len(PALETTE)], 1.0)
