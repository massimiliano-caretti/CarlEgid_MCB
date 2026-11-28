"""
A Sweet Home 3D home as one GLB for the web 3D viewer (interface/js/components/model3d_viewer.js): metres, Y up.

Nodes, so the viewer's part list can hide any of them: the walls of each level ("Walls", or "Walls · <level>"), the
floor of each room ("Floor · <room>"), ceilings only when asked (off: the house stays open from above), and one node
per visible piece of furniture, door and window, named after it, with one primitive per material of its model
(walls3d.py, furniture3d.py). Levels that are not viewable are left out.

The triangle budget keeps the panel fast on any machine: every piece gets at most its share, larger models are
simplified, and when the whole home is still over budget the largest pieces are simplified again.
"""

from __future__ import annotations

import time
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from engine.formats.cad.sh3d import furniture3d as furniture
from engine.formats.cad.sh3d import walls3d as walls
from engine.formats.cad.sh3d.model import Home

CM_TO_M = 0.01
MAX_TRIANGLES = 1_200_000                # the whole home
MAX_PIECE_TRIANGLES = 150_000            # one piece
CONVERTER_VERSION = 1                    # part of the viewer cache key: bump when the output changes

Primitive = furniture.Primitive


@dataclass
class Scene3D:
    name: str
    nodes: list[tuple[str, list[Primitive]]] = field(default_factory=list)   # centimetres, Sweet Home 3D's 3D frame
    notes: list[str] = field(default_factory=list)
    modelled: int = 0                    # pieces drawn from their own 3D model
    boxes: int = 0                       # pieces drawn as a box
    simplified: int = 0
    seconds: float = 0.0

    @property
    def triangles(self) -> int:
        return int(sum(len(faces) for _, primitives in self.nodes for _, faces, _ in primitives))


def _unique(name: str, seen: dict[str, int]) -> str:
    seen[name] = seen.get(name, 0) + 1
    return name if seen[name] == 1 else f"{name} ({seen[name]})"


def _viewable_levels(home: Home) -> list[str | None]:
    viewable = {level.id for level in home.levels if level.viewable}
    return [level_id for level_id in home.level_ids() if level_id is None or level_id in viewable]


def build_scene3d(home: Home, archive: zipfile.ZipFile | None, ceilings: bool = False,
                  max_triangles: int = MAX_TRIANGLES) -> Scene3D:
    """The nodes of a home (archive: the open .sh3d, for the pieces' models; None draws every piece as a box)."""
    started = time.perf_counter()
    scene = Scene3D(home.name or home.path.stem)
    levels = _viewable_levels(home)
    several = len([level for level in levels if level is not None]) > 1
    seen: dict[str, int] = {}
    source = furniture.ModelSource(archive, scene.notes) if archive is not None else None
    texture = source.texture_rgba if source is not None else (lambda entry: None)
    for level_id in levels:
        suffix = f" · {home.level_name(level_id)}" if several and home.level_name(level_id) else ""
        wall_list = walls.wall_meshes(home, level_id)
        if wall_list:
            primitives = []
            for (vertices, faces), wall in wall_list:
                primitives.append((vertices, faces,
                                   furniture.argb_to_rgba(wall.color, texture(wall.texture) or walls.WALL_RGBA)))
            scene.nodes.append((_unique("Walls" + suffix, seen), _merge_by_colour(primitives)))
        for label, (vertices, faces), rgba in walls.room_meshes(home, level_id, ceilings, texture):
            scene.nodes.append((_unique(label + suffix, seen), [(vertices, faces, rgba)]))
    pieces = [piece for piece in home.pieces if piece.visible and home.normal_level(piece.level) in levels
              and piece.width > 0 and piece.depth > 0 and piece.height > 0]
    share = max(2_000, min(MAX_PIECE_TRIANGLES, max_triangles // max(1, len(pieces)) * 4))
    first_piece = len(scene.nodes)
    for piece in pieces:
        level = walls.level_of(home, home.normal_level(piece.level))
        elevation = level.elevation if level is not None else 0.0
        primitives = None
        entry = furniture.model_entry(piece)
        loaded = source.model(entry, furniture.MAX_MODEL_TRIANGLES) if source and entry else None
        if loaded is not None:
            primitives = furniture.model_primitives(loaded, piece, elevation, texture(piece.texture))
            before = sum(len(f) for _, f, _ in primitives)
            primitives = furniture.simplify(primitives, share)
            scene.simplified += sum(len(f) for _, f, _ in primitives) < before
        if primitives:
            scene.modelled += 1
        else:
            primitives = [furniture.box_primitive(piece, elevation, texture(piece.texture))]
            scene.boxes += 1
        scene.nodes.append((_unique(furniture.piece_label(piece), seen), primitives))
    _fit_budget(scene, first_piece, max_triangles)
    if scene.boxes and source is not None:
        scene.notes.append(f"{scene.boxes} piece(s) drawn as boxes (no readable OBJ model in the file)")
    scene.seconds = time.perf_counter() - started
    return scene


def _merge_by_colour(primitives: list[Primitive]) -> list[Primitive]:
    """Primitives of the same colour joined into one (fewer draw calls in the viewer)."""
    groups: dict[tuple, list[Primitive]] = {}
    for primitive in primitives:
        groups.setdefault(primitive[2], []).append(primitive)
    merged = []
    for rgba, items in groups.items():
        offsets = np.cumsum([0] + [len(v) for v, _, _ in items[:-1]])
        merged.append((np.concatenate([v for v, _, _ in items]),
                       np.concatenate([f + offset for (_, f, _), offset in zip(items, offsets)]), rgba))
    return merged


def _fit_budget(scene: Scene3D, first_piece: int, max_triangles: int) -> None:
    """Halve the largest pieces until the whole home fits the budget (walls and floors are never simplified)."""
    for _ in range(64):
        excess = scene.triangles - max_triangles
        if excess <= 0:
            return
        index = max(range(first_piece, len(scene.nodes)), default=None,
                    key=lambda i: sum(len(f) for _, f, _ in scene.nodes[i][1]))
        if index is None:
            return
        name, primitives = scene.nodes[index]
        count = sum(len(f) for _, f, _ in primitives)
        if count <= 12:
            return
        scene.nodes[index] = (name, furniture.simplify(primitives, max(12, count // 2)))
        scene.simplified += 1


def scene_glb_bytes(scene: Scene3D) -> bytes:
    from engine.formats.mesh3d.scene.writers import pack_glb_nodes

    nodes = [(name, [(vertices * CM_TO_M, faces, rgba) for vertices, faces, rgba in primitives], np.zeros(3))
             for name, primitives in scene.nodes]
    extras = {"units_known": True, "source_format": "SH3D", "source_units": "cm"}
    return pack_glb_nodes(scene.name, nodes, "CarlEgid Sweet Home 3D conversion", extras)


def home_glb(path: Path, ceilings: bool = False, max_triangles: int = MAX_TRIANGLES) -> tuple[bytes, Scene3D]:
    """A .sh3d file as GLB bytes and the scene they came from (Sh3dError when the home cannot be read)."""
    from engine.formats.cad.sh3d.read import Sh3dError, read_home
    from engine.formats.common.safety import DamagedDocument, SafeZip, UnsafeDocument

    home = read_home(path)
    try:
        with SafeZip(path) as archive:                    # the archive limits are checked once more for the models
            scene = build_scene3d(home, archive.archive, ceilings, max_triangles)
    except (UnsafeDocument, DamagedDocument) as exc:
        raise Sh3dError(f"{Path(path).name}: models not read: {exc}") from None
    if not scene.nodes:
        raise Sh3dError(f"{Path(path).name}: the home has no walls, rooms or furniture to show in 3D")
    return scene_glb_bytes(scene), scene


def cached_home_glb(path: Path, cache_dir: Path, file_id: str) -> bytes:
    """
    home_glb through a cache keyed by the file id, its modification time and size and the converter version: an
    unchanged home opens again at once, an edited one is converted anew (written beside, then renamed into place).
    """
    import os
    import uuid

    stat = Path(path).stat()
    safe_id = "".join(ch for ch in str(file_id) if ch.isalnum() or ch in "-_")[:64] or "file"
    target = cache_dir / f"{safe_id}-{stat.st_mtime_ns}-{stat.st_size}-v{CONVERTER_VERSION}.glb"
    if target.is_file():
        return target.read_bytes()
    data, _ = home_glb(path)
    cache_dir.mkdir(parents=True, exist_ok=True)
    partial = cache_dir / f"{target.stem}.{uuid.uuid4().hex}.partial"
    partial.write_bytes(data)
    os.replace(partial, target)
    return data
