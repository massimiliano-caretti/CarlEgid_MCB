"""
Explicit, safe edits of a Sweet Home 3D home (sh3d_edit): each operation names what it changes, lengths in
centimetres and angles in degrees (Sweet Home 3D's own units; angles stored in radians, as in Home.xml).

  move          a piece to x / y / elevation, or by dx / dy / dz
  rotate        a piece to angle, or by a number of degrees
  resize        a piece's width / depth / height, or all by scale
  color         a piece's colour (#RRGGBB or a colour name; its texture is dropped, as in Sweet Home 3D)
  add_piece     a copy of a piece (same model, new place), or a box of a given size and colour
  remove_piece  a piece
  rename_room   a room
  wall          a wall's height / height_at_end / thickness
  add_wall      a straight wall from (x_start, y_start) to (x_end, y_end)

Pieces are named by their name (the second "Chair" is "Chair (2)", as in the 3D part list), or by id; walls by their
1-based number or id; rooms by name, number or "the unnamed room of 12.3 m²". The edits are spliced into Home.xml
(xml_splice.py: only the touched attributes and elements change); save.py writes the result as a new file.
"""

from __future__ import annotations

import math
import re
import uuid
from dataclasses import dataclass, field

from engine.formats.cad.sh3d.model import polygon_area
from engine.formats.cad.sh3d.xml_splice import Element, Splicer, number

PIECE_TAGS = ("pieceOfFurniture", "doorOrWindow", "light")
MAX_OPERATIONS = 200
MAX_LENGTH_CM = 100_000.0            # 1 km: anything larger is a typo
BOX_OBJ = """# A box made by CarlEgid (1 x 1 x 1, centred; Sweet Home 3D scales it to the piece's size)
v -0.5 0 -0.5
v 0.5 0 -0.5
v 0.5 0 0.5
v -0.5 0 0.5
v -0.5 1 -0.5
v 0.5 1 -0.5
v 0.5 1 0.5
v -0.5 1 0.5
f 1 2 3 4
f 8 7 6 5
f 1 5 6 2
f 2 6 7 3
f 3 7 8 4
f 4 8 5 1
"""


class EditError(ValueError):
    """An operation that cannot be applied (the text says why; nothing is written)."""


@dataclass
class EditResult:
    xml: str
    log: list[str] = field(default_factory=list)
    new_entries: dict[str, bytes] = field(default_factory=dict)      # content entries to add to the archive


# --------------------------------------------------------------------------- #
# Values
# --------------------------------------------------------------------------- #

def _length(op: dict, key: str, minimum: float | None = None) -> float | None:
    raw = op.get(key)
    if raw is None or raw == "":
        return None
    try:
        value = float(raw)
    except (TypeError, ValueError):
        raise EditError(f"{key} must be a number of centimetres (got {raw!r})") from None
    if not math.isfinite(value) or abs(value) > MAX_LENGTH_CM:
        raise EditError(f"{key} = {raw!r} is out of range")
    if minimum is not None and value < minimum:
        raise EditError(f"{key} must be at least {minimum:g} cm")
    return value


def _float(element: Element, splicer: Splicer, name: str, default: float = 0.0) -> float:
    try:
        return float(splicer.value(element, name) or default)
    except ValueError:
        return default


def _argb(colour) -> str:
    from engine.formats.mesh3d.scene.build import resolve_color

    try:
        rgba = resolve_color(colour)
    except (TypeError, ValueError):
        rgba = None
    if rgba is None:
        raise EditError(f"colour {colour!r} not understood: use #RRGGBB or a colour name")
    return "FF" + "".join(f"{round(max(0.0, min(1.0, c)) * 255):02X}" for c in rgba[:3])


def _new_id(tag: str) -> str:
    return f"{tag}-{uuid.uuid4()}"


# --------------------------------------------------------------------------- #
# Finding things
# --------------------------------------------------------------------------- #

class Home:
    """The elements of the document the operations work on, by kind, in document order."""

    def __init__(self, splicer: Splicer):
        self.splicer = splicer
        self.pieces = [e for e in splicer.elements if e.tag in PIECE_TAGS]
        self.walls = [e for e in splicer.root.children if e.tag == "wall"]
        self.rooms = [e for e in splicer.root.children if e.tag == "room"]
        self.levels = [e for e in splicer.root.children if e.tag == "level"]
        self.gone: set[int] = set()

    def piece_labels(self) -> list[tuple[str, Element]]:
        seen: dict[str, int] = {}
        labels = []
        for piece in self.pieces:
            if piece.start in self.gone:
                continue
            name = (self.splicer.value(piece, "name") or piece.get("catalogId") or piece.tag).strip()
            seen[name.lower()] = seen.get(name.lower(), 0) + 1
            labels.append((name if seen[name.lower()] == 1 else f"{name} ({seen[name.lower()]})", piece))
        return labels

    def piece(self, ref) -> Element:
        text = str(ref or "").strip()
        if not text:
            raise EditError("name the piece (its name, as in the plan, or its id)")
        labels = self.piece_labels()
        for label, piece in labels:
            if piece.get("id") == text or label.lower() == text.lower():
                return piece
        partial = [(label, piece) for label, piece in labels if text.lower() in label.lower()]
        if len(partial) == 1:
            return partial[0][1]
        if partial:
            raise EditError(f"{text!r} matches several pieces: {', '.join(label for label, _ in partial[:40])}")
        raise EditError(f"no piece called {text!r}; the pieces are: {', '.join(label for label, _ in labels[:60])}")

    def wall(self, ref) -> Element:
        text = str(ref if ref is not None else "").strip()
        for wall in self.walls:
            if wall.get("id") == text:
                return wall
        digits = re.sub(r"^\s*(wall|muro|parete)\s*", "", text, flags=re.IGNORECASE)
        if digits.isdigit() and 1 <= int(digits) <= len(self.walls):
            return self.walls[int(digits) - 1]
        raise EditError(f"no wall {text!r}: give its number 1-{len(self.walls)} (document order) or its id")

    def room(self, ref) -> Element:
        text = str(ref if ref is not None else "").strip()
        for index, room in enumerate(self.rooms, 1):
            name = (self.splicer.value(room, "name") or "").strip()
            if text.lower() in (name.lower(), str(index), (room.get("id") or "").lower()) and text:
                return room
            if not name and text.lower() == self._unnamed(room).lower():
                return room
        names = ", ".join((self.splicer.value(r, "name") or self._unnamed(r)) for r in self.rooms)
        raise EditError(f"no room {text!r}; the rooms are: {names or 'none'}")

    def _unnamed(self, room: Element) -> str:
        points = [(float(p.get("x") or 0), float(p.get("y") or 0)) for p in room.children if p.tag == "point"]
        return f"the unnamed room of {polygon_area(points) * 0.0001:.1f} m²"

    def level_of(self, element: Element) -> str | None:
        """The level an element stands on: its own attribute, else its furniture group's."""
        node = element
        while node is not None:
            if node.get("level"):
                return node.get("level")
            node = node.parent
        return None

    def default_level(self) -> str | None:
        if not self.levels:
            return None
        ordered = sorted(self.levels, key=lambda e: (float(e.get("elevation") or 0), int(float(e.get("elevationIndex") or -1))))
        return ordered[0].get("id")


# --------------------------------------------------------------------------- #
# Operations
# --------------------------------------------------------------------------- #

def _move(home: Home, op: dict) -> str:
    piece = home.piece(op.get("piece"))
    s = home.splicer
    changes = []
    for axis, attribute in (("x", "x"), ("y", "y"), ("elevation", "elevation")):
        value = _length(op, axis)
        if value is not None:
            if axis == "elevation" and value < 0:
                raise EditError("elevation cannot be below the floor")
            s.set(piece, attribute, value)
            changes.append(f"{axis} {number(value)}")
    for axis, attribute in (("dx", "x"), ("dy", "y"), ("dz", "elevation")):
        delta = _length(op, axis)
        if delta:
            value = _float(piece, s, attribute) + delta
            if attribute == "elevation" and value < 0:
                raise EditError("the piece would go below the floor")
            s.set(piece, attribute, value)
            changes.append(f"{attribute} {number(value)}")
    if not changes:
        raise EditError("move needs x / y / elevation or dx / dy / dz (centimetres)")
    return f"moved {_name(s, piece)}: " + ", ".join(changes)


def _rotate(home: Home, op: dict) -> str:
    piece = home.piece(op.get("piece"))
    s = home.splicer
    if op.get("angle") is not None:
        degrees = float(op["angle"])
    elif op.get("by") is not None:
        degrees = math.degrees(_float(piece, s, "angle")) + float(op["by"])
    else:
        raise EditError("rotate needs angle (degrees) or by (degrees to add)")
    if not math.isfinite(degrees):
        raise EditError("the angle must be a number of degrees")
    degrees %= 360
    s.set(piece, "angle", math.radians(degrees))
    return f"turned {_name(s, piece)} to {degrees:g}°"


def _resize(home: Home, op: dict) -> str:
    piece = home.piece(op.get("piece"))
    s = home.splicer
    scale = op.get("scale")
    changes = []
    for key in ("width", "depth", "height"):
        value = _length(op, key, minimum=0.1)
        if value is None and scale is not None:
            factor = float(scale)
            if not (0.01 <= factor <= 100):
                raise EditError("scale must be between 0.01 and 100")
            value = _float(piece, s, key, 1.0) * factor
        if value is not None:
            s.set(piece, key, value)
            changes.append(f"{key} {number(value)}")
    if not changes:
        raise EditError("resize needs width / depth / height (centimetres) or scale")
    for derived in ("depthInPlan", "heightInPlan", "widthInPlan"):
        if piece.get(derived) is not None:              # Sweet Home 3D recomputes them for a turned piece
            s.set(piece, derived, None)
    return f"resized {_name(s, piece)}: " + ", ".join(changes)


def _color(home: Home, op: dict) -> str:
    piece = home.piece(op.get("piece"))
    s = home.splicer
    argb = _argb(op.get("color"))
    s.set(piece, "color", argb)
    for child in piece.children:
        if child.tag == "texture" and child.get("attribute") is None:
            s.remove(child)                              # a colour replaces the piece's texture
    return f"coloured {_name(s, piece)} #{argb[2:]}"


def _add_piece(home: Home, op: dict, result: EditResult, entries: set[str]) -> str:
    s = home.splicer
    x, y = _length(op, "x"), _length(op, "y")
    if x is None or y is None:
        raise EditError("add_piece needs x and y (centimetres)")
    if op.get("copy_of"):
        source = home.piece(op.get("copy_of"))
        if source.tag == "doorOrWindow":
            raise EditError("doors and windows are not copied (they must sit in a wall): copy a piece of furniture")
        markup = s.element_text(source)
        level = home.level_of(source)
        markup = _with_attributes(markup, {"id": _new_id(source.tag), "x": number(x), "y": number(y),
                                           "level": level, "name": op.get("name"),
                                           "angle": None if op.get("angle") is None
                                           else number(math.radians(float(op["angle"]) % 360)),
                                           "elevation": None if op.get("elevation") is None
                                           else number(_length(op, "elevation", minimum=0))})
        s.add(markup)
        return f"added a copy of {_name(s, source)} at ({number(x)}, {number(y)})"
    width = _length(op, "width", minimum=0.1) or 50.0
    depth = _length(op, "depth", minimum=0.1) or 50.0
    height = _length(op, "height", minimum=0.1) or 50.0
    model, icon = _free_entries(entries, 2)
    result.new_entries[model] = BOX_OBJ.encode()
    result.new_entries[icon] = _icon_png(op.get("color"))
    name = str(op.get("name") or "Box")[:120]
    attributes = {"id": _new_id("pieceOfFurniture"), "level": op.get("level") or home.default_level(), "name": name,
                  "model": model, "icon": icon, "x": number(x), "y": number(y),
                  "elevation": number(_length(op, "elevation", minimum=0) or 0), "width": number(width),
                  "depth": number(depth), "height": number(height),
                  "angle": number(math.radians(float(op.get("angle") or 0) % 360)),
                  "color": _argb(op["color"]) if op.get("color") else None}
    s.add("<pieceOfFurniture" + "".join(f" {k}='{_quote(v)}'" for k, v in attributes.items() if v is not None) + "/>")
    return f"added a box {name!r} {number(width)} x {number(depth)} x {number(height)} cm at ({number(x)}, {number(y)})"


def _remove_piece(home: Home, op: dict) -> str:
    piece = home.piece(op.get("piece"))
    name = _name(home.splicer, piece)
    home.splicer.remove(piece)
    home.gone.add(piece.start)
    return f"removed {name}"


def _rename_room(home: Home, op: dict) -> str:
    room = home.room(op.get("room"))
    name = str(op.get("name") or "").strip()[:120]
    if not name:
        raise EditError("rename_room needs the new name")
    old = home.splicer.value(room, "name") or home._unnamed(room)
    home.splicer.set(room, "name", name)
    return f"renamed the room {old!r} to {name!r}"


def _wall(home: Home, op: dict) -> str:
    wall = home.wall(op.get("wall"))
    changes = []
    for key, attribute in (("height", "height"), ("height_at_end", "heightAtEnd"), ("thickness", "thickness")):
        value = _length(op, key, minimum=0.1)
        if value is not None:
            home.splicer.set(wall, attribute, value)
            changes.append(f"{key} {number(value)}")
    if not changes:
        raise EditError("wall needs height, height_at_end or thickness (centimetres)")
    return f"wall {home.walls.index(wall) + 1}: " + ", ".join(changes)


def _add_wall(home: Home, op: dict) -> str:
    ends = [_length(op, key) for key in ("x_start", "y_start", "x_end", "y_end")]
    if any(value is None for value in ends):
        raise EditError("add_wall needs x_start, y_start, x_end, y_end (centimetres)")
    if math.dist(ends[:2], ends[2:]) < 1:
        raise EditError("the wall must be at least 1 cm long")
    thickness = _length(op, "thickness", minimum=0.1) or 10.0
    attributes = {"id": _new_id("wall"), "level": op.get("level") or home.default_level(),
                  "xStart": number(ends[0]), "yStart": number(ends[1]), "xEnd": number(ends[2]),
                  "yEnd": number(ends[3]), "thickness": number(thickness),
                  "height": number(_length(op, "height", minimum=1)) if op.get("height") is not None else None,
                  "pattern": "hatchUp"}
    home.splicer.add("<wall" + "".join(f" {k}='{_quote(v)}'" for k, v in attributes.items() if v is not None) + "/>")
    return f"added a wall from ({number(ends[0])}, {number(ends[1])}) to ({number(ends[2])}, {number(ends[3])})"


OPERATIONS = {"move": _move, "rotate": _rotate, "resize": _resize, "color": _color, "remove_piece": _remove_piece,
              "rename_room": _rename_room, "wall": _wall, "add_wall": _add_wall}


def apply_operations(xml: str, operations: list[dict], entry_names: set[str]) -> EditResult:
    """Home.xml with the operations applied (EditError on the first one that cannot be: nothing is half done)."""
    if not isinstance(operations, list) or not operations:
        raise EditError("give a non-empty list of operations")
    if len(operations) > MAX_OPERATIONS:
        raise EditError(f"at most {MAX_OPERATIONS} operations per call")
    splicer = Splicer(xml)
    home = Home(splicer)
    result = EditResult(xml)
    entries = set(entry_names)
    for index, op in enumerate(operations, 1):
        if not isinstance(op, dict):
            raise EditError(f"operation {index} is not an object")
        kind = str(op.get("op") or "").strip()
        try:
            if kind == "add_piece":
                line = _add_piece(home, op, result, entries)
            elif kind in OPERATIONS:
                line = OPERATIONS[kind](home, op)
            else:
                raise EditError(f"unknown op {kind!r}: use {', '.join([*OPERATIONS, 'add_piece'])}")
        except EditError as exc:
            raise EditError(f"operation {index} ({kind or '?'}): {exc}") from None
        except (TypeError, ValueError) as exc:
            raise EditError(f"operation {index} ({kind or '?'}): {exc}") from None
        result.log.append(line)
    result.xml = splicer.text()
    return result


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #

def _name(splicer: Splicer, piece: Element) -> str:
    return repr((splicer.value(piece, "name") or piece.get("catalogId") or piece.tag).strip())


def _quote(value) -> str:
    from engine.formats.cad.sh3d.xml_splice import quote

    return quote(value)


def _with_attributes(markup: str, values: dict) -> str:
    """An element's markup (copied) with some attributes of its start tag set (None: left as they are)."""
    splicer = Splicer(f"<home>{markup}</home>")
    element = splicer.root.children[0]
    for name, value in values.items():
        if value is not None:
            splicer.set(element, name, str(value))
    text = splicer.text()
    return text[len("<home>"):-len("</home>")]


def _free_entries(entries: set[str], count: int) -> list[str]:
    """New numbered archive entries (Sweet Home 3D names its content 0, 1, 2...): never one in use."""
    used = {int(name.split("/")[0]) for name in entries if name.split("/")[0].isdigit()}
    start = max(used, default=-1) + 1
    names = [str(start + k) for k in range(count)]
    entries.update(names)
    return names


def _icon_png(colour) -> bytes:
    """A small square in the piece's colour: the icon Sweet Home 3D shows in its furniture list."""
    import io

    from PIL import Image

    rgb = (160, 166, 178)
    if colour:
        argb = _argb(colour)
        rgb = tuple(int(argb[k:k + 2], 16) for k in (2, 4, 6))
    buffer = io.BytesIO()
    Image.new("RGB", (64, 64), rgb).save(buffer, "PNG")
    return buffer.getvalue()
