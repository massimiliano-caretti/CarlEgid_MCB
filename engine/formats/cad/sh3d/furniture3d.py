"""
The pieces of a home in 3D, the way Sweet Home 3D places them (its ModelManager / HomePieceOfFurniture3D):

  1. the model's vertices turned by modelRotation (3 x 3, row-major) when the piece has one;
  2. normalised: centred on its bounding box and scaled to a 1 x 1 x 1 box;
  3. scaled to width x height x depth (width negated when the model is mirrored);
  4. a piece turned around the horizontal axes (pitch about X, then roll about Z) re-centred on its new box, whose
     height then replaces the piece's height;
  5. turned by -angle around the vertical axis and moved to (x, elevation + level elevation + height / 2, y).

Frame: Sweet Home 3D's 3D one, centimetres, X = plan x, Y up, Z = plan y (right-handed, as glTF).

The model is the archive entry the piece names: an OBJ (in a folder with its MTL and textures, or alone), or a zip
inside the archive holding one. Every read has a byte cap and a running budget for the whole home; a model that
cannot be read, is in another format, or is beyond the triangle budget becomes a box of the piece's size. Meshes
larger than their share of the budget are simplified by vertex clustering. Every model is parsed once, however many
pieces use it.
"""

from __future__ import annotations

import io
import math
import posixpath
import zipfile
from dataclasses import dataclass, field

import numpy as np

from engine.formats.cad.sh3d.model import Piece
from engine.formats.cad.sh3d.obj import Material, ObjError, ObjModel, parse_mtl, parse_obj, relative_entry, texture_colour

MIB = 1024 * 1024
MAX_MODEL_BYTES = 96 * MIB              # one OBJ entry
MAX_SIDE_BYTES = 16 * MIB               # an MTL or a texture
MAX_READ_BYTES = 768 * MIB              # all the model entries of one home together
MAX_MODEL_TRIANGLES = 2_000_000         # parsed from one OBJ before it is simplified
MAX_INNER_MEMBERS = 2_000               # entries of a zipped model
MINIMUM_SIZE = 0.001                    # cm: a flat model keeps a finite scale (Sweet Home 3D's minimum size)
BOX_FACES = np.array([[0, 2, 1], [0, 3, 2], [4, 5, 6], [4, 6, 7], [0, 1, 5], [0, 5, 4],
                      [1, 2, 6], [1, 6, 5], [2, 3, 7], [2, 7, 6], [3, 0, 4], [3, 4, 7]], dtype=np.int64)
BOX_RGBA = (0.70, 0.72, 0.78, 1.0)
GLASS_RGBA = (0.70, 0.85, 0.95, 1.0)

Primitive = tuple[np.ndarray, np.ndarray, tuple[float, float, float, float]]   # vertices, faces, rgba


@dataclass
class LoadedModel:
    obj: ObjModel
    materials: dict[str, Material] = field(default_factory=dict)


class ModelSource:
    """The model entries of one .sh3d (an open zipfile), read within the byte caps and the home's budget."""

    def __init__(self, archive: zipfile.ZipFile, notes: list[str]):
        self.archive = archive
        self.notes = notes
        self.read_bytes = 0
        self.cache: dict[str, LoadedModel | None] = {}
        self.textures: dict[str, tuple | None] = {}
        self.names = {info.filename: info for info in archive.infolist()}

    def _read(self, archive: zipfile.ZipFile, names: dict, name: str, cap: int) -> bytes | None:
        info = names.get(name)
        if info is None or info.is_dir() or info.flag_bits & 0x1 or info.file_size > cap:
            return None
        if self.read_bytes + info.file_size > MAX_READ_BYTES:
            return None
        try:
            with archive.open(info) as handle:
                data = handle.read(cap + 1)
        except (zipfile.BadZipFile, OSError, EOFError, NotImplementedError, ValueError):
            return None
        if len(data) > cap:
            return None
        self.read_bytes += len(data)
        return data

    def texture_rgba(self, entry: str) -> tuple[float, float, float, float] | None:
        """The mean colour of a texture picture of the home (None when absent or unreadable)."""
        if not entry:
            return None
        if entry not in self.textures:
            data = self._read(self.archive, self.names, entry, MAX_SIDE_BYTES)
            colour = texture_colour(data) if data else None
            self.textures[entry] = (*colour, 1.0) if colour else None
        return self.textures[entry]

    def model(self, entry: str, max_triangles: int) -> LoadedModel | None:
        if entry not in self.cache:
            self.cache[entry] = self._load(entry, max_triangles)
        return self.cache[entry]

    def _load(self, entry: str, max_triangles: int) -> LoadedModel | None:
        data = self._read(self.archive, self.names, entry, MAX_MODEL_BYTES)
        if data is None:
            return None
        archive, names = self.archive, self.names
        if data[:2] == b"PK":                               # a zipped model: its first OBJ
            try:
                archive = zipfile.ZipFile(io.BytesIO(data))
            except zipfile.BadZipFile:
                return None
            infos = archive.infolist()[:MAX_INNER_MEMBERS]
            names = {info.filename: info for info in infos}
            entry = next((info.filename for info in infos if info.filename.lower().endswith(".obj")), "")
            data = self._read(archive, names, entry, MAX_MODEL_BYTES) if entry else None
            if data is None:
                return None
        elif not _looks_like_obj(data):
            return None
        try:
            obj = parse_obj(data, max_triangles)
        except ObjError:
            return None
        materials: dict[str, Material] = {}
        for library in obj.libraries:
            name = relative_entry(entry, library)
            text = self._read(archive, names, name, MAX_SIDE_BYTES) if name else None
            if text is not None:
                library_materials = parse_mtl(text)
                for material in library_materials.values():
                    self._texture(archive, names, name, material)
                materials.update(library_materials)
        return LoadedModel(obj, materials)

    def _texture(self, archive, names, mtl_entry: str, material: Material) -> None:
        """A textured material takes its picture's mean colour (tinted by Kd when Kd is not white)."""
        if not material.texture:
            return
        name = relative_entry(mtl_entry, material.texture)
        data = self._read(archive, names, name, MAX_SIDE_BYTES) if name else None
        colour = texture_colour(data) if data else None
        if colour is not None:
            material.rgba = (*(c * k for c, k in zip(colour, material.rgba[:3])), material.rgba[3])


def _looks_like_obj(data: bytes) -> bool:
    head = data[:65536].decode("utf-8", errors="replace")
    return "\nv " in head or head.startswith("v ") or "\nf " in head


# --------------------------------------------------------------------------- #
# Colours
# --------------------------------------------------------------------------- #

def argb_to_rgba(value: int | None, default=BOX_RGBA) -> tuple[float, float, float, float]:
    """Sweet Home 3D colours are ARGB integers; the alpha byte is 0 in many files, so it is ignored (opaque)."""
    if value is None:
        return default
    return ((value >> 16 & 255) / 255, (value >> 8 & 255) / 255, (value & 255) / 255, 1.0)


# --------------------------------------------------------------------------- #
# Placement
# --------------------------------------------------------------------------- #

def _rotation_x(angle: float) -> np.ndarray:
    c, s = math.cos(angle), math.sin(angle)
    return np.array([[1, 0, 0], [0, c, -s], [0, s, c]], dtype=np.float64)


def _rotation_y(angle: float) -> np.ndarray:
    c, s = math.cos(angle), math.sin(angle)
    return np.array([[c, 0, s], [0, 1, 0], [-s, 0, c]], dtype=np.float64)


def _rotation_z(angle: float) -> np.ndarray:
    c, s = math.cos(angle), math.sin(angle)
    return np.array([[c, -s, 0], [s, c, 0], [0, 0, 1]], dtype=np.float64)


def place(vertices: np.ndarray, piece: Piece, level_elevation: float) -> np.ndarray:
    """A model's vertices (its own frame) placed like Sweet Home 3D places the piece (the steps in the docstring)."""
    points = np.asarray(vertices, dtype=np.float64)
    if piece.model_rotation is not None:
        points = points @ np.asarray(piece.model_rotation, dtype=np.float64).reshape(3, 3).T
    low, high = points.min(axis=0), points.max(axis=0)
    points = (points - (low + high) / 2) / np.maximum(high - low, MINIMUM_SIZE)
    points = points * np.array([-piece.width if piece.mirrored else piece.width, piece.height, piece.depth])
    height = piece.height
    if piece.pitch or piece.roll:
        turn = _rotation_z(-piece.roll) @ _rotation_x(-piece.pitch)
        points = points @ turn.T
        low, high = points.min(axis=0), points.max(axis=0)
        points = points - (low + high) / 2
        height = max(MINIMUM_SIZE, float(high[1] - low[1]))
    points = points @ _rotation_y(-piece.angle).T
    return points + np.array([piece.x, piece.elevation + level_elevation + height / 2, piece.y])


def unit_box() -> np.ndarray:
    return np.array([[x, y, z] for y in (-0.5, 0.5) for x, z in ((-0.5, -0.5), (0.5, -0.5), (0.5, 0.5), (-0.5, 0.5))])


def box_primitive(piece: Piece, level_elevation: float, texture: tuple | None = None) -> Primitive:
    """The piece as a box of its size (a model that cannot be read), in its colour or its texture's."""
    plain = Piece(**{**piece.__dict__, "model_rotation": None})
    default = texture or (GLASS_RGBA if piece.door_or_window else BOX_RGBA)
    return place(unit_box(), plain, level_elevation), BOX_FACES.copy(), argb_to_rgba(piece.color, default)


def model_primitives(loaded: LoadedModel, piece: Piece, level_elevation: float,
                     texture: tuple | None = None) -> list[Primitive]:
    """
    One primitive per material of the model, placed; the piece's material colours, then its colour, then the mean
    colour of its texture replace the model's own (each material keeps its opacity, as Sweet Home 3D does).
    """
    placed = place(loaded.obj.vertices, piece, level_elevation)
    primitives = []
    for material_name, faces in loaded.obj.groups:
        own = loaded.materials.get(material_name, Material()).rgba
        if material_name in piece.material_colors:
            rgba = argb_to_rgba(piece.material_colors[material_name])
        elif piece.color is not None:
            rgba = argb_to_rgba(piece.color)
        else:
            rgba = texture or own
        rgba = (*rgba[:3], own[3])                       # a coloured window keeps its glass see-through
        used = np.unique(faces)
        remap = np.full(len(placed), -1, dtype=np.int64)
        remap[used] = np.arange(len(used))
        primitives.append((placed[used], remap[faces], rgba))
    return primitives


# --------------------------------------------------------------------------- #
# Simplification
# --------------------------------------------------------------------------- #

def cluster(vertices: np.ndarray, faces: np.ndarray, cells: int) -> tuple[np.ndarray, np.ndarray]:
    """
    Vertex clustering on a grid of `cells` per side of the bounding box: the vertices of a cell merged at their mean,
    the faces that collapse or repeat another dropped.
    """
    low, high = vertices.min(axis=0), vertices.max(axis=0)
    step = np.maximum(high - low, 1e-9) / cells
    keys = np.floor((vertices - low) / step).astype(np.int64)
    keys = np.minimum(keys, cells - 1)
    _, inverse = np.unique(keys, axis=0, return_inverse=True)
    inverse = inverse.reshape(-1)
    count = int(inverse.max()) + 1
    merged = np.zeros((count, 3))
    np.add.at(merged, inverse, vertices)
    merged /= np.bincount(inverse, minlength=count)[:, None]
    mapped = inverse[faces]
    keep = (mapped[:, 0] != mapped[:, 1]) & (mapped[:, 1] != mapped[:, 2]) & (mapped[:, 0] != mapped[:, 2])
    mapped = mapped[keep]
    _, first = np.unique(np.sort(mapped, axis=1), axis=0, return_index=True)   # triangles merged into one
    return merged, mapped[np.sort(first)]


def simplify(primitives: list[Primitive], target: int) -> list[Primitive]:
    """The primitives of one piece under `target` triangles (coarser grids until they fit; empty ones dropped)."""
    total = sum(len(f) for _, f, _ in primitives)
    if total <= target:
        return primitives
    cells = max(4, int(math.sqrt(target / 2) * 1.6))
    for _ in range(8):
        reduced = [(v, f, c) for v, f, c in (cluster(v, f, cells) + (c,) for v, f, c in primitives) if len(f)]
        if sum(len(f) for _, f, _ in reduced) <= target or cells <= 4:
            return reduced
        cells = max(4, int(cells * 0.7))
    return reduced


def piece_label(piece: Piece) -> str:
    return (piece.name or piece.catalog_id or "piece").strip()[:80]


def model_entry(piece: Piece) -> str:
    """The archive entry of the piece's model ('' when it names none)."""
    entry = (piece.model or "").replace("\\", "/").strip()
    if not entry or entry.startswith("/") or "://" in entry:
        return ""
    entry = posixpath.normpath(entry)
    return "" if entry.startswith("..") else entry
