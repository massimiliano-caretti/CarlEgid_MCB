"""
Doors and windows: which is which, their plan symbols (a door's leaf and swing arc from its sashes, a window's thin
double line) and where they are ("in the north wall of the kitchen", "between the hall and the kitchen"), with the
compass' north when the home has one, else the top of the plan taken as north.
"""

from __future__ import annotations

import math

from engine.formats.cad.sh3d.model import Home, Piece, Point, Wall

WINDOW_WORDS = ("window", "finestra", "fenetre", "fenêtre", "ventana", "fenster", "janela", "skylight", "lucernario",
                "velux", "porthole", "oblò", "oblo")
DOOR_WORDS = ("door", "porta", "porte", "puerta", "tür", "tuer", "gate", "cancello", "garage")
WINDOW_SILL_CM = 30.0                 # an opening raised above this is a window
DOOR_MIN_HEIGHT_CM = 170.0
COMPASS_POINTS = ("north", "north-east", "east", "south-east", "south", "south-west", "west", "north-west")
ARC_STEPS = 16


def is_door(piece: Piece) -> bool:
    words = f"{piece.catalog_id} {piece.name}".lower()
    if any(word in words for word in WINDOW_WORDS):
        return False
    if any(word in words for word in DOOR_WORDS):
        return True
    return piece.elevation < WINDOW_SILL_CM and piece.height >= DOOR_MIN_HEIGHT_CM


def _to_plan(piece: Piece, local: list[Point]) -> list[Point]:
    """Piece-local points (origin at the piece's back-left corner, x along its width, y along its depth) on the plan."""
    cos, sin = math.cos(piece.angle), math.sin(piece.angle)
    out = []
    for x, y in local:
        if piece.mirrored:
            x = piece.width - x
        dx, dy = x - piece.width / 2, y - piece.depth / 2
        out.append((piece.x + dx * cos - dy * sin, piece.y + dx * sin + dy * cos))
    return out


def _wall_band(piece: Piece) -> tuple[float, float]:
    """(back, front) of the part of the piece's depth that sits in the wall, in cm from its back."""
    back = min(max(piece.wall_distance, 0.0), 1.0) * piece.depth
    front = min(piece.depth, back + max(min(piece.wall_thickness, 1.0), 0.0) * piece.depth)
    return (back, front) if front > back else (0.0, piece.depth)


def cut_out(piece: Piece) -> list[Point]:
    """The opening in the wall: the piece's width over the part of its depth inside the wall."""
    back, front = _wall_band(piece)
    return _to_plan(piece, [(0, back), (piece.width, back), (piece.width, front), (0, front)])


def door_strokes(piece: Piece) -> list[list[Point]]:
    """A door's leaves and swing arcs (one per sash; one leaf over the whole width when the file gives none)."""
    front = _wall_band(piece)[1]
    sashes = piece.sashes or [(0.0, front / piece.depth if piece.depth else 1.0, 1.0, 0.0, -math.pi / 2)]
    strokes = []
    for x_axis, y_axis, width, start, end in sashes:
        hx, hy = x_axis * piece.width, y_axis * piece.depth
        radius = width * piece.width
        # Sash angles turn counter-clockwise on screen (Y up), the plan's Y points down: hence the minus
        arc = [(hx + radius * math.cos(start + (end - start) * k / ARC_STEPS),
                hy - radius * math.sin(start + (end - start) * k / ARC_STEPS)) for k in range(ARC_STEPS + 1)]
        strokes.append(_to_plan(piece, [(hx, hy), arc[-1]]))               # the open leaf
        strokes.append(_to_plan(piece, arc))                               # its swing
    return strokes


def window_strokes(piece: Piece) -> list[list[Point]]:
    """A window's two thin lines along the wall, with the end ticks."""
    w = piece.width
    back, front = _wall_band(piece)
    first, second = back + (front - back) * 0.35, back + (front - back) * 0.65
    return [_to_plan(piece, [(0, first), (w, first)]), _to_plan(piece, [(0, second), (w, second)]),
            _to_plan(piece, [(0, back), (0, front)]), _to_plan(piece, [(w, back), (w, front)])]


# --------------------------------------------------------------------------- #
# Where an opening is
# --------------------------------------------------------------------------- #

def _segment_distance(point: Point, a: Point, b: Point) -> tuple[float, Point, Point]:
    """(distance, nearest point, unit direction a->b) of a point to a segment."""
    dx, dy = b[0] - a[0], b[1] - a[1]
    length = math.hypot(dx, dy) or 1e-9
    t = max(0.0, min(1.0, ((point[0] - a[0]) * dx + (point[1] - a[1]) * dy) / length ** 2))
    near = (a[0] + t * dx, a[1] + t * dy)
    return math.dist(point, near), near, (dx / length, dy / length)


def host_wall(home: Home, piece: Piece) -> tuple[Wall, Point] | None:
    """The wall of the piece's level nearest to its centre and the wall's direction there (None far from any)."""
    best = None
    for wall in home.on_level(home.walls, home.normal_level(piece.level)):
        line = wall.centre_line()
        for a, b in zip(line, line[1:]):
            distance, _near, direction = _segment_distance((piece.x, piece.y), a, b)
            if best is None or distance < best[0]:
                best = (distance, wall, direction)
    if best is None or best[0] > best[1].thickness / 2 + max(piece.depth, 30.0):
        return None
    return best[1], best[2]


def compass_word(home: Home, vector: Point) -> str:
    """The compass point a plan direction faces (Y down); north from the compass, else the top of the plan."""
    bearing = math.degrees(math.atan2(vector[0], -vector[1]))
    if home.compass is not None:
        bearing -= math.degrees(home.compass.north_direction)
    return COMPASS_POINTS[int(((bearing % 360) + 22.5) // 45) % 8]


def placement(home: Home, piece: Piece) -> str:
    """'in the north wall of Kitchen', 'between Hall and Kitchen', or 'in a wall outside the rooms'."""
    found = host_wall(home, piece)
    if found is None:
        room = home.room_of(piece)
        return f"in {room.label}" if room is not None else "outside the rooms"
    wall, (ux, uy) = found
    normal = (-uy, ux)
    reach = wall.thickness / 2 + 25.0
    sides = []
    for sign in (1, -1):
        probe = Piece("", piece.x + sign * normal[0] * reach, piece.y + sign * normal[1] * reach, 0, 0, 0,
                      level=piece.level)
        room = home.room_of(probe)
        sides.append((sign, room))
    rooms = [(sign, room) for sign, room in sides if room is not None]
    if len(rooms) == 2 and rooms[0][1] is not rooms[1][1]:
        names = sorted(room.label for _sign, room in rooms)
        return f"between {names[0]} and {names[1]}"
    if not rooms:
        return "in a wall outside the rooms"
    sign, room = rooms[0]
    outward = (-sign * normal[0], -sign * normal[1])          # from the room towards the wall
    return f"in the {compass_word(home, outward)} wall of {room.label}"


def north_note(home: Home) -> str:
    return ("north from the home's compass" if home.compass is not None
            else "no compass in the file: the top of the plan is taken as north")
