"""
Reading a .sh3d: the zip is opened within the archive budget, only its Home.xml entry is read (with a byte cap) and
parsed with entity declarations refused; textures, icons and 3D models are not read here (the 3D view, scene3d.py,
reads the models and textures it draws in memory, each with its own cap). A file without Home.xml
was saved by Sweet Home 3D before 5.3: its only description is a Java-serialised object, which is never deserialised.
"""

from __future__ import annotations

import math
from pathlib import Path
from xml.etree import ElementTree

from engine.formats.cad.sh3d.model import Compass, Home, Level, Piece, Room, Wall

MIB = 1024 * 1024
MAX_FILE_BYTES = 1024 * MIB          # the textures and models are never read: only Home.xml counts
MAX_XML_BYTES = 64 * MIB
MAX_ELEMENTS = 400_000
JAVA_STREAM = b"\xac\xed"            # the magic number of a Java object stream

OLD_VERSION = ("it was saved by a Sweet Home 3D version older than 5.3, which stores the home only as a Java object "
               "(CarlEgid does not decode Java objects). Open it in Sweet Home 3D 5.3 or later and save it again "
               "(File > Save), then CarlEgid can read it.")


class Sh3dError(ValueError):
    """Not a readable Sweet Home 3D file (the message says why)."""


class OldSh3dFile(Sh3dError):
    """A home saved before Sweet Home 3D 5.3 (no Home.xml): it must be re-saved by a newer version."""


# --------------------------------------------------------------------------- #
# The archive
# --------------------------------------------------------------------------- #

def home_xml(path: Path, max_bytes: int = MAX_FILE_BYTES, max_xml_bytes: int = MAX_XML_BYTES) -> bytes:
    """The bytes of the Home.xml entry (Sh3dError / OldSh3dFile when the file has none or cannot give it)."""
    from engine.formats.common.budget import check_size
    from engine.formats.common.safety import DamagedDocument, MissingMember, SafeZip, UnsafeDocument

    path = Path(path)
    check_size(path, max_bytes, Sh3dError, "{name} is larger than {mb} MB")
    with open(path, "rb") as handle:
        head = handle.read(4)
    if head.startswith(JAVA_STREAM):
        raise OldSh3dFile(f"{path.name}: {OLD_VERSION}")
    if not head.startswith(b"PK"):
        raise Sh3dError(f"{path.name} is not a Sweet Home 3D file (not a zip archive)")
    try:
        with SafeZip(path, max_member_read=max_xml_bytes) as archive:
            if "Home.xml" not in archive:
                if "Home" in archive:
                    raise OldSh3dFile(f"{path.name}: {OLD_VERSION}")
                raise Sh3dError(f"{path.name} is a zip without a Sweet Home 3D home (no Home.xml or Home entry)")
            return archive.read("Home.xml", max_xml_bytes)
    except MissingMember as exc:
        raise Sh3dError(f"{path.name}: missing entry {exc}") from None
    except (UnsafeDocument, DamagedDocument) as exc:
        raise Sh3dError(f"{path.name} not read: {exc}") from None


def read_home(path: Path, max_bytes: int = MAX_FILE_BYTES, max_xml_bytes: int = MAX_XML_BYTES) -> Home:
    from engine.formats.common.safety import DamagedDocument, UnsafeDocument, safe_xml

    path = Path(path)
    data = home_xml(path, max_bytes, max_xml_bytes)
    try:
        root = safe_xml(data)
    except (UnsafeDocument, DamagedDocument) as exc:
        raise Sh3dError(f"{path.name}: Home.xml not read: {exc}") from None
    if root.tag != "home":
        raise Sh3dError(f"{path.name}: Home.xml has no <home> element (found <{root.tag}>)")
    return parse_home(root, path)


# --------------------------------------------------------------------------- #
# Home.xml
# --------------------------------------------------------------------------- #

def _number(element: ElementTree.Element, name: str, default: float | None = 0.0) -> float | None:
    raw = element.get(name)
    if raw is None:
        return default
    try:
        value = float(raw)
    except ValueError:
        return default
    return value if math.isfinite(value) else default


def _flag(element: ElementTree.Element, name: str, default: bool) -> bool:
    raw = element.get(name)
    return default if raw is None else raw.strip().lower() == "true"


def _color(element: ElementTree.Element, name: str) -> int | None:
    """An ARGB colour attribute (Home.xml writes them in hexadecimal, as 'FF763700'); None when absent or unreadable."""
    raw = (element.get(name) or "").strip()
    try:
        return int(raw, 16) & 0xFFFFFFFF if raw else None
    except ValueError:
        return None


def _texture(element: ElementTree.Element, attribute: str | None) -> str:
    """The picture entry of a <texture> child (attribute: floorTexture, leftSideTexture...; None for a piece's)."""
    for texture in element.findall("texture"):
        if texture.get("attribute") == attribute:
            return texture.get("image") or ""
    return ""


def _rotation(element: ElementTree.Element) -> tuple[float, ...] | None:
    try:
        values = tuple(float(v) for v in (element.get("modelRotation") or "").split())
    except ValueError:
        return None
    return values if len(values) == 9 and all(math.isfinite(v) for v in values) else None


def _points(element: ElementTree.Element) -> list[tuple[float, float]]:
    return [(_number(point, "x"), _number(point, "y")) for point in element.findall("point")]


def _piece(element: ElementTree.Element, level: str | None, group: str) -> Piece:
    return Piece(name=element.get("name") or element.get("catalogId") or element.tag,
                 x=_number(element, "x"), y=_number(element, "y"),
                 width=_number(element, "width"), depth=_number(element, "depth"),
                 height=_number(element, "height"), angle=_number(element, "angle"),
                 elevation=_number(element, "elevation"), level=element.get("level") or level,
                 door_or_window=element.tag == "doorOrWindow" or _flag(element, "doorOrWindow", False),
                 visible=_flag(element, "visible", True), catalog_id=element.get("catalogId") or "", group=group,
                 mirrored=_flag(element, "modelMirrored", False),
                 wall_thickness=_number(element, "wallThickness", 1.0), wall_distance=_number(element, "wallDistance"),
                 sashes=[(_number(sash, "xAxis"), _number(sash, "yAxis"), _number(sash, "width"),
                          _number(sash, "startAngle"), _number(sash, "endAngle"))
                         for sash in element.findall("sash")[:8]],
                 model=element.get("model") or "", model_rotation=_rotation(element),
                 pitch=_number(element, "pitch"), roll=_number(element, "roll"), color=_color(element, "color"),
                 texture=_texture(element, None),
                 material_colors={material.get("name") or "": color for material in element.findall("material")[:64]
                                  if (color := _color(material, "color")) is not None})


FURNITURE_TAGS = ("pieceOfFurniture", "doorOrWindow", "light")


def _furniture(element: ElementTree.Element, home: Home, level: str | None = None, group: str = "",
               depth: int = 0) -> None:
    """The pieces of a container (the home or a furniture group, nested groups included)."""
    for child in element:
        if child.tag in FURNITURE_TAGS:
            home.pieces.append(_piece(child, level, group))
        elif child.tag == "furnitureGroup" and depth < 32:
            home.groups += 1
            name = child.get("name") or f"group {home.groups}"
            _furniture(child, home, child.get("level") or level, group or name, depth + 1)


def parse_home(root: ElementTree.Element, path: Path) -> Home:
    count = sum(1 for _ in root.iter())
    if count > MAX_ELEMENTS:
        raise Sh3dError(f"{path.name}: Home.xml has more than {MAX_ELEMENTS:,} elements: too large to read")
    home = Home(path=path, name=root.get("name") or path.stem, version=root.get("version") or "",
                wall_height=_number(root, "wallHeight", None))
    for element in root.findall("level"):
        home.levels.append(Level(id=element.get("id") or "", name=element.get("name") or "",
                                 elevation=_number(element, "elevation"),
                                 floor_thickness=_number(element, "floorThickness"),
                                 height=_number(element, "height"),
                                 elevation_index=int(_number(element, "elevationIndex", -1)),
                                 viewable=_flag(element, "viewable", True) and _flag(element, "visible", True)))
    for element in root.findall("wall"):
        home.walls.append(Wall(start=(_number(element, "xStart"), _number(element, "yStart")),
                               end=(_number(element, "xEnd"), _number(element, "yEnd")),
                               thickness=_number(element, "thickness"), height=_number(element, "height", None),
                               height_at_end=_number(element, "heightAtEnd", None),
                               arc_extent=_number(element, "arcExtent", None), level=element.get("level"),
                               id=element.get("id") or "", at_start=element.get("wallAtStart"),
                               at_end=element.get("wallAtEnd"), color=_color(element, "leftSideColor"),
                               texture=_texture(element, "leftSideTexture")))
    for element in root.findall("room"):
        home.rooms.append(Room(name=(element.get("name") or "").strip(), points=_points(element),
                               level=element.get("level"), area_visible=_flag(element, "areaVisible", False),
                               floor_visible=_flag(element, "floorVisible", True),
                               ceiling_visible=_flag(element, "ceilingVisible", True),
                               floor_color=_color(element, "floorColor"),
                               ceiling_color=_color(element, "ceilingColor"),
                               floor_texture=_texture(element, "floorTexture"),
                               ceiling_texture=_texture(element, "ceilingTexture")))
    _furniture(root, home)
    for element in root.findall("label"):
        text = (element.findtext("text") or "").strip()
        if text:
            home.labels.append((text, (_number(element, "x"), _number(element, "y")), element.get("level")))
    for element in root.findall("dimensionLine"):
        home.dimension_lines.append(((_number(element, "xStart"), _number(element, "yStart")),
                                     (_number(element, "xEnd"), _number(element, "yEnd")), element.get("level")))
    for element in root.findall("polyline"):
        home.polylines.append((_points(element), _flag(element, "closedPath", False), element.get("level")))
    compass = root.find("compass")
    if compass is not None:
        home.compass = Compass(x=_number(compass, "x"), y=_number(compass, "y"),
                               diameter=_number(compass, "diameter", 100.0),
                               north_direction=_number(compass, "northDirection"),
                               latitude=_number(compass, "latitude", None),
                               longitude=_number(compass, "longitude", None),
                               time_zone=compass.get("timeZone") or "", visible=_flag(compass, "visible", True))
    return home
