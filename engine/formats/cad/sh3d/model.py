"""The plan of a Sweet Home 3D home (lengths in centimetres, angles in radians, Y pointing down as in the plan view)
and the plane geometry the summary needs: shoelace area, perimeter, point in polygon, wall lengths and outlines."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from pathlib import Path

Point = tuple[float, float]
ARC_STEPS = 24                       # segments of a round wall's centre line


@dataclass
class Level:
    id: str
    name: str
    elevation: float = 0.0
    floor_thickness: float = 0.0
    height: float = 0.0
    elevation_index: int = -1
    viewable: bool = True


@dataclass
class Wall:
    start: Point
    end: Point
    thickness: float
    height: float | None = None       # None: the home's default wall height
    height_at_end: float | None = None
    arc_extent: float | None = None   # radians; None or 0 for a straight wall
    level: str | None = None
    id: str = ""
    at_start: str | None = None       # the id of the wall joined at its start / end (None for a free end)
    at_end: str | None = None
    color: int | None = None          # ARGB of its left side (None: the default colour)
    texture: str = ""                 # the archive entry of its left side's texture picture

    def centre_line(self) -> list[Point]:
        """The wall's centre line: two points, or ARC_STEPS + 1 along a round wall."""
        centre = arc_centre(self.start, self.end, self.arc_extent)
        if centre is None:
            return [self.start, self.end]
        cx, cy = centre
        radius = math.dist(centre, self.start)
        first = math.atan2(self.start[1] - cy, self.start[0] - cx)
        extent = abs(self.arc_extent or 0.0)
        # The sweep that lands on the end point (the other one would draw the complementary arc)
        sweep = min((extent, -extent), key=lambda s: math.dist(
            (cx + radius * math.cos(first + s), cy + radius * math.sin(first + s)), self.end))
        return [(cx + radius * math.cos(first + sweep * k / ARC_STEPS),
                 cy + radius * math.sin(first + sweep * k / ARC_STEPS)) for k in range(ARC_STEPS + 1)]

    @property
    def length(self) -> float:
        chord = math.dist(self.start, self.end)
        extent = abs(self.arc_extent or 0.0)
        if extent < 1e-9 or chord < 1e-9:
            return chord
        return chord / 2 / math.sin(extent / 2) * extent        # radius x angle

    def outline(self) -> list[Point]:
        """The wall's footprint: its centre line offset by half the thickness on both sides (joints not mitred)."""
        line = self.centre_line()
        half = self.thickness / 2
        left, right = [], []
        for index, (x, y) in enumerate(line):
            ax, ay = line[max(0, index - 1)]
            bx, by = line[min(len(line) - 1, index + 1)]
            dx, dy = bx - ax, by - ay
            norm = math.hypot(dx, dy) or 1.0
            nx, ny = -dy / norm * half, dx / norm * half
            left.append((x + nx, y + ny))
            right.append((x - nx, y - ny))
        return left + right[::-1]


@dataclass
class Room:
    name: str
    points: list[Point]
    level: str | None = None
    area_visible: bool = False
    floor_visible: bool = True
    ceiling_visible: bool = True
    floor_color: int | None = None    # ARGB
    ceiling_color: int | None = None
    floor_texture: str = ""           # archive entries of the texture pictures
    ceiling_texture: str = ""

    @property
    def area(self) -> float:
        return polygon_area(self.points)

    @property
    def perimeter(self) -> float:
        return polygon_perimeter(self.points)

    @property
    def label(self) -> str:
        """Its name, or 'the unnamed room of 12.3 m²' (rooms without a name told apart by their area)."""
        return self.name or f"the unnamed room of {self.area * 0.0001:.1f} m²"


@dataclass
class Piece:
    """A piece of furniture, a light or a door / window, its centre at (x, y), turned by angle."""
    name: str
    x: float
    y: float
    width: float
    depth: float
    height: float
    angle: float = 0.0
    elevation: float = 0.0
    level: str | None = None
    door_or_window: bool = False
    visible: bool = True
    catalog_id: str = ""
    group: str = ""                   # the furniture group it belongs to ("" when none)
    mirrored: bool = False
    wall_thickness: float = 1.0       # a door / window: the part of its depth inside the wall (fraction) ...
    wall_distance: float = 0.0        # ... and where that part starts from its back (fraction)
    # A door / window's sashes: (x axis, y axis, width) as fractions of the piece's width / depth / width, and the
    # start and end angles in radians (counter-clockwise on screen)
    sashes: list[tuple[float, float, float, float, float]] = field(default_factory=list)
    # Its 3D look: the zip entry of its model, the 3 x 3 rotation (row-major) applied to the model before it is
    # normalised, the turns around the horizontal axes, its colour and per-material colours (ARGB)
    model: str = ""
    model_rotation: tuple[float, ...] | None = None
    pitch: float = 0.0
    roll: float = 0.0
    color: int | None = None
    texture: str = ""                 # the archive entry of a texture laid over the whole piece
    material_colors: dict[str, int] = field(default_factory=dict)

    def corners(self) -> list[Point]:
        cos, sin = math.cos(self.angle), math.sin(self.angle)
        half_w, half_d = self.width / 2, self.depth / 2
        return [(self.x + dx * cos - dy * sin, self.y + dx * sin + dy * cos)
                for dx, dy in ((-half_w, -half_d), (half_w, -half_d), (half_w, half_d), (-half_w, half_d))]


@dataclass
class Compass:
    x: float
    y: float
    diameter: float
    north_direction: float            # radians, clockwise from the top of the plan
    latitude: float | None = None     # radians
    longitude: float | None = None
    time_zone: str = ""
    visible: bool = True


@dataclass
class Home:
    path: Path
    name: str = ""
    version: str = ""
    wall_height: float | None = None
    levels: list[Level] = field(default_factory=list)
    walls: list[Wall] = field(default_factory=list)
    rooms: list[Room] = field(default_factory=list)
    pieces: list[Piece] = field(default_factory=list)
    labels: list[tuple[str, Point, str | None]] = field(default_factory=list)
    dimension_lines: list[tuple[Point, Point, str | None]] = field(default_factory=list)
    polylines: list[tuple[list[Point], bool, str | None]] = field(default_factory=list)
    compass: Compass | None = None
    groups: int = 0

    def level_ids(self) -> list[str | None]:
        """The levels in their plan order (elevation, then elevation index); [None] for a home without levels."""
        if not self.levels:
            return [None]
        ordered = sorted(self.levels, key=lambda level: (level.elevation, level.elevation_index))
        return [level.id for level in ordered]

    def level_name(self, level_id: str | None) -> str:
        for level in self.levels:
            if level.id == level_id:
                return level.name
        return ""

    def normal_level(self, level_id: str | None) -> str | None:
        """The level an item stands on: its own when known, else the first one (None for a home without levels)."""
        known = {level.id for level in self.levels}
        return level_id if level_id in known else self.level_ids()[0]

    def on_level(self, items, level_id: str | None) -> list:
        """The items (with a `level` attribute) standing on a level."""
        return [item for item in items if self.normal_level(item.level) == level_id]

    def room_of(self, piece: Piece) -> Room | None:
        """The smallest room of the piece's level whose outline holds its centre."""
        rooms = [room for room in self.on_level(self.rooms, self.normal_level(piece.level))
                 if point_in_polygon((piece.x, piece.y), room.points)]
        return min(rooms, key=lambda room: room.area, default=None)


# --------------------------------------------------------------------------- #
# Plane geometry
# --------------------------------------------------------------------------- #

def polygon_area(points: list[Point]) -> float:
    """Area enclosed by a polygon (shoelace formula), in the square of its units; 0 below three points."""
    if len(points) < 3:
        return 0.0
    twice = 0.0
    for (x0, y0), (x1, y1) in zip(points, points[1:] + points[:1]):
        twice += x0 * y1 - x1 * y0
    return abs(twice) / 2


def polygon_perimeter(points: list[Point]) -> float:
    if len(points) < 2:
        return 0.0
    return sum(math.dist(a, b) for a, b in zip(points, points[1:] + points[:1]))


def centroid(points: list[Point]) -> Point:
    """Area centroid of a polygon (the mean of the vertices for a degenerate one)."""
    twice, cx, cy = 0.0, 0.0, 0.0
    for (x0, y0), (x1, y1) in zip(points, points[1:] + points[:1]):
        cross = x0 * y1 - x1 * y0
        twice += cross
        cx += (x0 + x1) * cross
        cy += (y0 + y1) * cross
    if abs(twice) < 1e-9:
        count = max(1, len(points))
        return sum(p[0] for p in points) / count, sum(p[1] for p in points) / count
    return cx / (3 * twice), cy / (3 * twice)


def point_in_polygon(point: Point, polygon: list[Point]) -> bool:
    """Even-odd ray casting: whether the point lies inside the polygon (a point on an edge may go either way)."""
    x, y = point
    inside = False
    for (x0, y0), (x1, y1) in zip(polygon, polygon[1:] + polygon[:1]):
        if (y0 > y) != (y1 > y) and x < x0 + (y - y0) * (x1 - x0) / (y1 - y0):
            inside = not inside
    return inside


def arc_centre(start: Point, end: Point, extent: float | None) -> Point | None:
    """
    Centre of the circle through start and end that an arc of `extent` radians spans, on the side Sweet Home 3D
    bends a round wall: on the chord's perpendicular bisector, (chord / 2) / tan(extent / 2) away, towards the
    chord direction turned a quarter turn (screen axes). None for a straight wall.
    """
    chord = math.dist(start, end)
    if not extent or abs(math.sin(extent / 2)) < 1e-9 or chord < 1e-9:
        return None
    ux, uy = (end[0] - start[0]) / chord, (end[1] - start[1]) / chord
    offset = chord / 2 / math.tan(extent / 2)
    mx, my = (start[0] + end[0]) / 2, (start[1] + end[1]) / 2
    return mx - uy * offset, my + ux * offset
