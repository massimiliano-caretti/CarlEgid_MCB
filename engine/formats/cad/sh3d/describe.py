"""
What a home holds, measured by CarlEgid from its plan: levels, rooms (shoelace area, perimeter), walls, doors and
windows, furniture with the room each stands in, floor area per level, bounds and the compass. Lengths in the file
are centimetres; the summary gives metres and square metres.
"""

from __future__ import annotations

import math
from collections import Counter
from pathlib import Path

from engine.formats.cad.sh3d.model import Home, Piece
from engine.formats.cad.sh3d.read import MAX_FILE_BYTES, read_home

CM = 0.01
CM2 = 0.0001
MAX_LISTED = 80                       # rooms / pieces listed one by one in the text; the rest are counted


def _m(value: float | None, digits: int = 2) -> float | None:
    return None if value is None else round(value * CM, digits)


def app_version(raw: str) -> str:
    """'6000' -> '6.0', '7200' -> '7.2' (the home's version number is major x 1000 + minor x 100)."""
    try:
        number = int(raw)
    except ValueError:
        return raw
    return f"{number // 1000}.{number % 1000 // 100}" if number >= 1000 else raw


def bounds(home: Home) -> tuple[float, float, float, float] | None:
    """(xmin, ymin, xmax, ymax) in cm of the walls, rooms and visible pieces; None for an empty plan."""
    xs, ys = [], []
    for wall in home.walls:
        for x, y in wall.outline():
            xs.append(x)
            ys.append(y)
    for room in home.rooms:
        xs += [p[0] for p in room.points]
        ys += [p[1] for p in room.points]
    for piece in home.pieces:
        if piece.visible:
            for x, y in piece.corners():
                xs.append(x)
                ys.append(y)
    return (min(xs), min(ys), max(xs), max(ys)) if xs else None


def _piece_entry(home: Home, piece: Piece) -> dict:
    room = home.room_of(piece)
    entry = {"name": piece.name, "width_m": _m(piece.width), "depth_m": _m(piece.depth), "height_m": _m(piece.height),
             "level": home.level_name(home.normal_level(piece.level)) or None,
             "room": room.label if room is not None else None}
    if piece.elevation:
        entry["elevation_m"] = _m(piece.elevation)
    if piece.door_or_window:
        from engine.formats.cad.sh3d.openings import is_door, placement

        entry["kind"] = "door" if is_door(piece) else "window"
        entry["where"] = placement(home, piece)
    if piece.group:
        entry["group"] = piece.group
    if not piece.visible:
        entry["hidden"] = True
    return entry


def _wall_summary(home: Home, walls) -> dict:
    heights = [wall.height if wall.height is not None else home.wall_height for wall in walls]
    known = [h for h in heights if h is not None]
    return {"count": len(walls), "total_length_m": round(sum(wall.length for wall in walls) * CM, 2),
            "thickness_m": sorted({_m(wall.thickness, 3) for wall in walls}),
            "height_m": sorted({_m(h) for h in known}),
            "round": sum(1 for wall in walls if wall.arc_extent and abs(wall.arc_extent) > 1e-6),
            "sloping": sum(1 for wall in walls if wall.height_at_end is not None and wall.height is not None
                           and abs(wall.height_at_end - wall.height) > 0.05)}


def summary(home: Home) -> dict:
    """The structured summary (also the arch_read result)."""
    levels = []
    for level_id in home.level_ids():
        level = next((item for item in home.levels if item.id == level_id), None)
        rooms = home.on_level(home.rooms, level_id)
        pieces = home.on_level(home.pieces, level_id)
        entry = {"name": level.name if level else "(single level)",
                 "rooms": len(rooms), "floor_area_m2": round(sum(room.area for room in rooms) * CM2, 2),
                 "walls": len(home.on_level(home.walls, level_id)),
                 "doors_windows": sum(1 for piece in pieces if piece.door_or_window),
                 "furniture": sum(1 for piece in pieces if not piece.door_or_window)}
        if level is not None:
            entry.update(elevation_m=_m(level.elevation), height_m=_m(level.height),
                         floor_thickness_m=_m(level.floor_thickness))
            if not level.viewable:
                entry["hidden"] = True
        levels.append(entry)
    data: dict = {"file": home.path.name, "format": f"Sweet Home 3D home (Home.xml, saved by version "
                                                     f"{app_version(home.version) or 'unknown'})",
                  "units": "metres and square metres (the file stores centimetres)",
                  "levels": levels,
                  "rooms": [{"name": room.name or "unnamed room", "level": home.level_name(home.normal_level(room.level))
                             or None, "area_m2": round(room.area * CM2, 2), "perimeter_m": round(room.perimeter * CM, 2)}
                            for room in home.rooms],
                  "walls": _wall_summary(home, home.walls),
                  "doors_windows": [_piece_entry(home, p) for p in home.pieces if p.door_or_window],
                  "furniture": [_piece_entry(home, p) for p in home.pieces if not p.door_or_window]}
    if home.wall_height is not None:
        data["default_wall_height_m"] = _m(home.wall_height)
    box = bounds(home)
    if box is not None:
        data["bounds_m"] = {"x_min": _m(box[0]), "y_min": _m(box[1]), "x_max": _m(box[2]), "y_max": _m(box[3]),
                            "width": _m(box[2] - box[0]), "depth": _m(box[3] - box[1])}
    if home.compass is not None:
        data["compass"] = _compass(home)
    others = {"labels": len(home.labels), "dimension_lines": len(home.dimension_lines),
              "polylines": len(home.polylines), "furniture_groups": home.groups}
    data["other"] = {key: value for key, value in others.items() if value}
    return data


def _compass(home: Home) -> dict:
    compass = home.compass
    north = math.degrees(compass.north_direction) % 360
    entry = {"north_deg_clockwise_from_plan_top": round(north, 1)}
    if compass.latitude is not None and compass.longitude is not None:
        entry["latitude_deg"] = round(math.degrees(compass.latitude), 4)
        entry["longitude_deg"] = round(math.degrees(compass.longitude), 4)
    if compass.time_zone:
        entry["time_zone"] = compass.time_zone
    return entry


# --------------------------------------------------------------------------- #
# Text
# --------------------------------------------------------------------------- #

def _size(entry: dict) -> str:
    return f"{entry['width_m']:g} x {entry['depth_m']:g} x {entry['height_m']:g} m"


def _where(entry: dict, many_levels: bool) -> str:
    if "where" in entry:
        parts = [f"{entry['kind']} {entry['where']}"]
    else:
        parts = [f"in {entry['room']}" if entry["room"] else "outside the rooms"]
    if many_levels and entry["level"]:
        parts.append(f"level {entry['level']}")
    if entry.get("hidden"):
        parts.append("hidden")
    return ", ".join(parts)


def describe_home(home: Home) -> str:
    data = summary(home)
    many = len(home.levels) > 1
    lines = [f"Sweet Home 3D home {home.path.name}: {data['format']}. Measured by CarlEgid from the plan "
             "(lengths in m, areas in m²; areas by the shoelace formula on the room outlines)."]
    lines.append(f"Levels ({len(data['levels'])}):")
    for level in data["levels"]:
        head = f"- {level['name']}"
        if "elevation_m" in level:
            head += f": elevation {level['elevation_m']:g} m, height {level['height_m']:g} m"
        lines.append(f"{head}; {level['rooms']} rooms, floor area {level['floor_area_m2']:g} m² (sum of the rooms), "
                     f"{level['walls']} walls, {level['doors_windows']} doors/windows, {level['furniture']} pieces")
    if data["rooms"]:
        lines.append(f"Rooms ({len(data['rooms'])}):")
        for room in data["rooms"][:MAX_LISTED]:
            where = f" [{room['level']}]" if many and room["level"] else ""
            lines.append(f"- {room['name']}{where}: {room['area_m2']:g} m², perimeter {room['perimeter_m']:g} m")
    walls = data["walls"]
    if walls["count"]:
        text = (f"Walls: {walls['count']}, total length {walls['total_length_m']:g} m, thickness "
                f"{', '.join(f'{t:g}' for t in walls['thickness_m'])} m")
        if walls["height_m"]:
            text += f", height {', '.join(f'{h:g}' for h in walls['height_m'])} m"
        extras = [f"{walls[key]} {key}" for key in ("round", "sloping") if walls[key]]
        lines.append(text + (f" ({', '.join(extras)})" if extras else ""))
    for key, title in (("doors_windows", "Doors and windows"), ("furniture", "Furniture")):
        items = data[key]
        if not items:
            continue
        note = ""
        if key == "doors_windows":
            from engine.formats.cad.sh3d.openings import north_note

            note = f"; {north_note(home)}"
        lines.append(f"{title} ({len(items)}{note}):")
        for entry in items[:MAX_LISTED]:
            lines.append(f"- {entry['name']}: {_size(entry)}, {_where(entry, many)}")
        if len(items) > MAX_LISTED:
            rest = Counter(entry["name"] for entry in items[MAX_LISTED:])
            lines.append("- and " + ", ".join(f"{n} x {name}" for name, n in rest.most_common(30)))
    if "bounds_m" in data:
        box = data["bounds_m"]
        lines.append(f"Plan size: {box['width']:g} x {box['depth']:g} m")
    if "compass" in data:
        compass = data["compass"]
        text = f"Compass: north {compass['north_deg_clockwise_from_plan_top']:g}° clockwise from the top of the plan"
        if "latitude_deg" in compass:
            text += f", latitude {compass['latitude_deg']:g}°, longitude {compass['longitude_deg']:g}°"
        lines.append(text)
    if data["other"]:
        lines.append("Also: " + ", ".join(f"{value} {key.replace('_', ' ')}" for key, value in data["other"].items()))
    return "\n".join(lines)


def short_description(path: Path, max_bytes: int = MAX_FILE_BYTES) -> str:
    """One line for an uploaded home."""
    from engine.formats.cad.sh3d.read import OldSh3dFile

    try:
        home = read_home(path, max_bytes)
    except OldSh3dFile:
        return "Sweet Home 3D home saved before version 5.3: re-save it in Sweet Home 3D to be read"
    area = sum(room.area for room in home.rooms) * CM2
    pieces = sum(1 for piece in home.pieces if not piece.door_or_window)
    openings = len(home.pieces) - pieces
    levels = f"{len(home.levels)} levels, " if len(home.levels) > 1 else ""
    return (f"Sweet Home 3D home: {levels}{len(home.rooms)} rooms ({area:.1f} m²), {len(home.walls)} walls, "
            f"{openings} doors/windows, {pieces} pieces of furniture")
