"""
Walls and room floors of a home in 3D (Sweet Home 3D's 3D frame: centimetres, X = plan x, Y up, Z = plan y).

A straight wall is a box along its centre line, thickness wide, with real through-holes where its doors and windows
stand (engine/formats/mesh3d/primitives.wall: the face cut into the grid of the opening edges, no boolean operation).
A door / window opens a wall when its centre lies within the wall's thickness (plus its own depth), it runs along the
wall (within 15 degrees) and it stands on the wall's level: the hole is its width along the wall and its height from
its elevation. Holes that overlap are merged. A sloping wall (heightAtEnd) has its top cut along the slope. An end
joined to another wall is lengthened by half the other wall's thickness so corners close. A round wall is a chain of
short boxes along its arc (without holes). A room floor is its polygon (ear clipping, concave rooms included) at the
level's elevation; ceilings, off by default, at the level's height.
"""

from __future__ import annotations

import math

import numpy as np

from engine.formats.cad.sh3d.model import Home, Level, Piece, Room, Wall
from engine.formats.mesh3d import primitives as prim

DEFAULT_WALL_HEIGHT = 250.0
WALL_RGBA = (0.93, 0.91, 0.87, 1.0)
FLOOR_RGBA = (0.80, 0.68, 0.52, 1.0)
CEILING_RGBA = (0.97, 0.97, 0.95, 1.0)
PARALLEL_SINE = math.sin(math.radians(15))
MIN_OPENING = 1.0                      # cm: thinner cuts are ignored
MERGE_GAP = 0.5                        # cm: openings closer than this become one hole

Mesh = tuple[np.ndarray, np.ndarray]


def level_of(home: Home, level_id: str | None) -> Level | None:
    return next((level for level in home.levels if level.id == level_id), None)


def level_bottom(home: Home, level_id: str | None) -> float:
    """Where the walls of a level start: its elevation, less its floor thickness above the lowest level."""
    level = level_of(home, home.normal_level(level_id))
    if level is None:
        return 0.0
    lowest = min(item.elevation for item in home.levels)
    return level.elevation - (level.floor_thickness if level.elevation > lowest else 0.0)


def wall_heights(home: Home, wall: Wall) -> tuple[float, float]:
    level = level_of(home, home.normal_level(wall.level))
    default = home.wall_height or (level.height if level and level.height else DEFAULT_WALL_HEIGHT)
    start = wall.height if wall.height and wall.height > 0 else default
    end = wall.height_at_end if wall.height_at_end and wall.height_at_end > 0 else start
    if level is not None and level_bottom(home, wall.level) < level.elevation:
        start, end = start + level.floor_thickness, end + level.floor_thickness   # through the floor slab
    return start, end


# --------------------------------------------------------------------------- #
# Openings
# --------------------------------------------------------------------------- #

def _merge(rects: list[list[float]]) -> list[list[float]]:
    """Rectangles (x0, z0, x1, z1) merged until none overlaps or nearly touches another."""
    rects = [list(r) for r in rects]
    merged = True
    while merged:
        merged = False
        for i in range(len(rects)):
            for j in range(i + 1, len(rects)):
                a, b = rects[i], rects[j]
                if (a[0] <= b[2] + MERGE_GAP and b[0] <= a[2] + MERGE_GAP
                        and a[1] <= b[3] + MERGE_GAP and b[1] <= a[3] + MERGE_GAP):
                    rects[i] = [min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3])]
                    rects.pop(j)
                    merged = True
                    break
            if merged:
                break
    return rects


def openings(wall: Wall, doors: list[Piece], length: float, height: float, offset: float, lift: float
             ) -> list[tuple[float, float, float, float]]:
    """
    The holes of a straight wall as (offset, bottom, width, height) along its lengthened face: `offset` is how much
    the start was lengthened, `lift` how far the level's floor is above the wall's bottom.
    """
    (sx, sy), (ex, ey) = wall.start, wall.end
    chord = math.dist(wall.start, wall.end)
    ux, uy = (ex - sx) / chord, (ey - sy) / chord
    direction = math.atan2(uy, ux)
    rects = []
    for piece in doors:
        dx, dy = piece.x - sx, piece.y - sy
        along, across = dx * ux + dy * uy, -dx * uy + dy * ux
        if abs(across) > wall.thickness / 2 + piece.depth / 2 + 1.0:
            continue
        if abs(math.sin(piece.angle - direction)) > PARALLEL_SINE:
            continue
        x0 = max(0.0, along - piece.width / 2 + offset)
        x1 = min(length, along + piece.width / 2 + offset)
        z0 = max(0.0, piece.elevation + lift)
        z1 = min(height, piece.elevation + lift + piece.height)
        if x1 - x0 >= MIN_OPENING and z1 - z0 >= MIN_OPENING:
            rects.append([x0, z0, x1, z1])
    return [(x0, z0, x1 - x0, z1 - z0) for x0, z0, x1, z1 in _merge(rects)]


# --------------------------------------------------------------------------- #
# Walls
# --------------------------------------------------------------------------- #

def _joined_extension(home_walls: dict[str, Wall], wall: Wall, joined: str | None) -> float:
    other = home_walls.get(joined or "")
    if other is None:
        return 0.0
    return max(other.thickness, 0.0) / 2


def _to_world(local: np.ndarray, start, unit, shift: float, bottom: float) -> np.ndarray:
    """Wall-local (along, across, up) points to the 3D frame."""
    ux, uy = unit
    along, across, up = local[:, 0] + shift, local[:, 1], local[:, 2]
    x = start[0] + ux * along - uy * across
    z = start[1] + uy * along + ux * across
    return np.column_stack([x, bottom + up, z])


def straight_wall(home: Home, wall: Wall, doors: list[Piece], walls_by_id: dict[str, Wall]) -> Mesh | None:
    chord = math.dist(wall.start, wall.end)
    if chord < 1e-6 or wall.thickness <= 0:
        return None
    unit = ((wall.end[0] - wall.start[0]) / chord, (wall.end[1] - wall.start[1]) / chord)
    head = _joined_extension(walls_by_id, wall, wall.at_start)
    tail = _joined_extension(walls_by_id, wall, wall.at_end)
    length = chord + head + tail
    start_height, end_height = wall_heights(home, wall)
    height = max(start_height, end_height)
    level = level_of(home, home.normal_level(wall.level))
    bottom = level_bottom(home, wall.level)
    lift = (level.elevation - bottom) if level is not None else 0.0
    holes = openings(wall, doors, length, height, head, lift)
    try:
        local, faces = prim.wall(length, height, wall.thickness, holes)
    except prim.ShapeError:
        local, faces = prim.wall(length, height, wall.thickness, [])
    local = local + np.array([length / 2, 0.0, height / 2])
    if abs(start_height - end_height) > 1e-6:                          # sloping top
        share = np.clip((local[:, 0] - head) / chord, 0.0, 1.0)
        top = start_height + (end_height - start_height) * share
        local[:, 2] = np.minimum(local[:, 2], top)
    return _to_world(local, wall.start, unit, -head, bottom), faces


def round_wall(home: Home, wall: Wall) -> Mesh | None:
    line = wall.centre_line()
    start_height, end_height = wall_heights(home, wall)
    bottom = level_bottom(home, wall.level)
    step = abs(wall.arc_extent or 0.0) / max(1, len(line) - 1)
    overlap = wall.thickness / 2 * abs(math.tan(step / 2)) + 0.1
    pieces_v, pieces_f, base = [], [], 0
    for index, (a, b) in enumerate(zip(line, line[1:])):
        chord = math.dist(a, b)
        if chord < 1e-6:
            continue
        height = start_height + (end_height - start_height) * (index + 0.5) / (len(line) - 1)
        unit = ((b[0] - a[0]) / chord, (b[1] - a[1]) / chord)
        local, faces = prim.wall(chord + 2 * overlap, height, wall.thickness, [])
        local = local + np.array([(chord + 2 * overlap) / 2, 0.0, height / 2])
        pieces_v.append(_to_world(local, a, unit, -overlap, bottom))
        pieces_f.append(faces + base)
        base += len(local)
    if not pieces_v:
        return None
    return np.concatenate(pieces_v), np.concatenate(pieces_f)


def wall_meshes(home: Home, level_id: str | None) -> list[tuple[Mesh, Wall]]:
    """The walls of one level with their holes."""
    walls = home.on_level(home.walls, level_id)
    walls_by_id = {wall.id: wall for wall in home.walls if wall.id}
    doors = [piece for piece in home.on_level(home.pieces, level_id) if piece.door_or_window and piece.visible]
    meshes = []
    for wall in walls:
        round_ = wall.arc_extent and abs(math.sin(wall.arc_extent / 2)) > 1e-6
        mesh = round_wall(home, wall) if round_ else straight_wall(home, wall, doors, walls_by_id)
        if mesh is not None:
            meshes.append((mesh, wall))
    return meshes


# --------------------------------------------------------------------------- #
# Floors and ceilings
# --------------------------------------------------------------------------- #

def _clean(points: list[tuple[float, float]]) -> np.ndarray:
    """The polygon without repeated or collinear points (ear clipping needs strictly convex corners to cut)."""
    pts = [p for i, p in enumerate(points) if math.dist(p, points[i - 1]) > 1e-6] if len(points) > 1 else points
    changed = True
    while changed and len(pts) > 3:
        changed = False
        for i in range(len(pts)):
            a, b, c = pts[i - 1], pts[i], pts[(i + 1) % len(pts)]
            if abs((b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])) < 1e-6:
                pts.pop(i)
                changed = True
                break
    return np.array(pts, dtype=np.float64).reshape(-1, 2)


def room_surface(room: Room, elevation: float) -> Mesh | None:
    """A room's polygon as a flat surface at the elevation (None for a degenerate room)."""
    points = _clean(room.points)
    if len(points) < 3:
        return None
    area = 0.5 * float(np.dot(points[:, 0], np.roll(points[:, 1], -1)) - np.dot(points[:, 1], np.roll(points[:, 0], -1)))
    if abs(area) < 1e-6:
        return None
    if area < 0:
        points = points[::-1].copy()
    try:
        triangles = np.array(prim.triangulate_polygon(points), dtype=np.int64).reshape(-1, 3)
    except prim.ShapeError:                       # a self-crossing outline: a fan, right for convex rooms
        triangles = np.array([[0, k, k + 1] for k in range(1, len(points) - 1)], dtype=np.int64)
    vertices = np.column_stack([points[:, 0], np.full(len(points), elevation), points[:, 1]])
    return vertices, triangles


def room_meshes(home: Home, level_id: str | None, ceilings: bool, texture=lambda entry: None
                ) -> list[tuple[str, Mesh, tuple]]:
    """(label, mesh, rgba) of every floor (and ceiling, when asked) of a level; texture: picture entry -> rgba."""
    from engine.formats.cad.sh3d.furniture3d import argb_to_rgba

    level = level_of(home, level_id)
    elevation = level.elevation if level is not None else 0.0
    height = (level.height if level is not None and level.height else home.wall_height or DEFAULT_WALL_HEIGHT)
    out = []
    for room in home.on_level(home.rooms, level_id):
        if room.floor_visible:
            mesh = room_surface(room, elevation + 0.05)
            if mesh is not None:
                out.append((f"Floor · {room.label}", mesh,
                            argb_to_rgba(room.floor_color, texture(room.floor_texture) or FLOOR_RGBA)))
        if ceilings and room.ceiling_visible:
            mesh = room_surface(room, elevation + height)
            if mesh is not None:
                out.append((f"Ceiling · {room.label}", mesh,
                            argb_to_rgba(room.ceiling_color, texture(room.ceiling_texture) or CEILING_RGBA)))
    return out
