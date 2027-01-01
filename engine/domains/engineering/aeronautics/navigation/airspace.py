"""OpenAir airspace files and the check of a track against their horizontal and vertical limits."""

from __future__ import annotations

import re
from typing import Sequence

from engine.domains.engineering.aeronautics import AeroError

from engine.domains.engineering.aeronautics.navigation.planning import (
    FT, NM,
)


# --------------------------------------------------------------------------- #
# OpenAir airspace
# --------------------------------------------------------------------------- #

def _openair_point(text: str) -> tuple[float, float]:
    match = re.match(r"\s*(\d+):(\d+)(?::(\d+(?:\.\d+)?))?\s*([NS])\s*,?\s*(\d+):(\d+)(?::(\d+(?:\.\d+)?))?\s*([EW])",
                     text, re.I)
    if not match:
        match_dec = re.match(r"\s*(\d+(?:\.\d+)?)\s*([NS])\s*,?\s*(\d+(?:\.\d+)?)\s*([EW])", text, re.I)
        if not match_dec:
            raise AeroError(f"OpenAir: unreadable coordinate {text.strip()!r}")
        lat, ns, lon, ew = match_dec.groups()
        return (float(lat) * (1 if ns.upper() == "N" else -1), float(lon) * (1 if ew.upper() == "E" else -1))
    d1, m1, s1, ns, d2, m2, s2, ew = match.groups()
    lat = int(d1) + int(m1) / 60 + float(s1 or 0) / 3600
    lon = int(d2) + int(m2) / 60 + float(s2 or 0) / 3600
    return (lat if ns.upper() == "N" else -lat, lon if ew.upper() == "E" else -lon)


def _arc(center: tuple[float, float], start: tuple[float, float] | None, end: tuple[float, float] | None,
         radius_nm: float | None, a0: float | None, a1: float | None, clockwise: bool) -> list[tuple[float, float]]:
    from engine.domains.humanities.geography.coords import direct, inverse

    if radius_nm is None:
        first = inverse(center[0], center[1], start[0], start[1])
        last = inverse(center[0], center[1], end[0], end[1])
        radius = first["distance_m"]
        a0, a1 = first["azimuth1_deg"], last["azimuth1_deg"]
    else:
        radius = radius_nm * NM
    sweep = (a1 - a0) % 360 if clockwise else -((a0 - a1) % 360)
    if sweep == 0:
        sweep = 360 if clockwise else -360
    steps = max(4, int(abs(sweep) / 5))
    points = []
    for k in range(steps + 1):
        azimuth = a0 + sweep * k / steps
        dest = direct(center[0], center[1], azimuth % 360, radius)
        points.append((dest["lat"], dest["lon"]))
    return points


def read_openair(text: str) -> dict:
    spaces: list[dict] = []
    current: dict | None = None
    center: tuple[float, float] | None = None
    clockwise = True
    for raw in str(text).splitlines():
        line = raw.split("*", 1)[0].strip()
        if not line:
            continue
        key, _, value = line.partition(" ")
        key, value = key.upper(), value.strip()
        if key == "AC":
            current = {"class": value, "name": "", "floor": "", "ceiling": "", "polygon": []}
            spaces.append(current)
            center, clockwise = None, True
        elif current is None:
            continue
        elif key == "AN":
            current["name"] = value
        elif key == "AL":
            current["floor"] = value
        elif key == "AH":
            current["ceiling"] = value
        elif key == "DP":
            current["polygon"].append(_openair_point(value))
        elif key == "V":
            name, _, setting = value.partition("=")
            if name.strip().upper() == "X":
                center = _openair_point(setting)
            elif name.strip().upper() == "D":
                clockwise = setting.strip() != "-"
        elif key == "DC" and center is not None:
            current["polygon"] += _arc(center, None, None, float(value), 0.0, 360.0, True)
            current["circle"] = {"center": center, "radius_NM": float(value)}
        elif key == "DA" and center is not None:
            radius, start, end = (float(v) for v in value.split(","))
            current["polygon"] += _arc(center, None, None, radius, start, end, clockwise)
        elif key == "DB" and center is not None:
            first, second = value.split(",", 1) if value.count(",") == 1 else _split_db(value)
            current["polygon"] += _arc(center, _openair_point(first), _openair_point(second), None, None, None,
                                       clockwise)
    if not spaces:
        raise AeroError("no airspace (AC) record: not an OpenAir file")
    for space in spaces:
        space["floor_m"] = _limit_m(space["floor"])
        space["ceiling_m"] = _limit_m(space["ceiling"])
    return {"airspaces": len(spaces), "classes": sorted({s["class"] for s in spaces}),
            "list": [{k: v for k, v in s.items() if k != "polygon"} | {"vertices": len(s["polygon"])}
                     for s in spaces][:300], "_spaces": spaces}


def _split_db(value: str) -> tuple[str, str]:
    match = re.match(r"(.+?[EW])\s*,\s*(.+)", value, re.I)
    if not match:
        raise AeroError(f"OpenAir DB: two coordinates expected in {value!r}")
    return match.group(1), match.group(2)


def _limit_m(text: str) -> dict:
    """{value_m, reference: AMSL | AGL | FL | SFC | UNL} of an OpenAir limit."""
    t = text.upper().replace(" ", "")
    if t in ("GND", "SFC", "0", "0FT", "0M"):
        return {"value_m": 0.0, "reference": "SFC"}
    if t.startswith("UNL"):
        return {"value_m": None, "reference": "UNL"}
    if t.startswith("FL"):
        return {"value_m": int(re.sub(r"\D", "", t)) * 100 * FT, "reference": "FL"}
    match = re.match(r"(\d+(?:\.\d+)?)(FT|F|M(?!SL))?(AMSL|MSL|AGL|AGND|ASFC|SFC|GND)?", t)  # (review 2026-10-29)
    if not match:
        return {"value_m": None, "reference": "unknown", "text": text}
    number = float(match.group(1)) * (1.0 if match.group(2) == "M" else FT)
    ref = match.group(3) or "AMSL"
    return {"value_m": number, "reference": "AGL" if ref in ("AGL", "AGND", "ASFC", "SFC", "GND") else "AMSL"}


def _inside(lat: float, lon: float, polygon: list[tuple[float, float]]) -> bool:
    inside = False
    n = len(polygon)
    for i in range(n):
        (y1, x1), (y2, x2) = polygon[i], polygon[(i + 1) % n]
        if (y1 > lat) != (y2 > lat):
            x = x1 + (lat - y1) * (x2 - x1) / (y2 - y1)
            if x > lon:
                inside = not inside
    return inside


def airspace_check(spaces: list[dict], points: Sequence[dict], altitude_key: str = "alt",
                   ignore_classes: Sequence[str] = ()) -> dict:
    """points [{lat, lon, alt (m AMSL), t?}]: the airspaces entered, with the first time / point."""
    found: dict[str, dict] = {}
    unsure = set()
    for space in spaces:
        if space["class"] in ignore_classes or len(space["polygon"]) < 3:
            continue
        lats = [p[0] for p in space["polygon"]]
        lons = [p[1] for p in space["polygon"]]
        box = (min(lats), max(lats), min(lons), max(lons))
        floor, ceiling = space["floor_m"], space["ceiling_m"]
        for index, point in enumerate(points):
            lat, lon = point["lat"], point["lon"]
            if not (box[0] <= lat <= box[1] and box[2] <= lon <= box[3]) or not _inside(lat, lon, space["polygon"]):
                continue
            alt = point.get(altitude_key)
            if floor["reference"] == "AGL" or ceiling["reference"] == "AGL" or alt is None:
                unsure.add(f"{space['class']} {space['name']}")
                below = floor["value_m"] or 0.0
                vertical = alt is None or floor["reference"] == "AGL" or alt >= below
            else:
                vertical = ((floor["value_m"] or 0.0) <= alt and (ceiling["value_m"] is None or alt <= ceiling["value_m"]))
            if vertical:
                key = f"{space['class']} {space['name']}"
                if key not in found:
                    found[key] = {"airspace": space["name"], "class": space["class"], "floor": space["floor"],
                                  "ceiling": space["ceiling"], "first_point": index, "time": point.get("t"),
                                  "altitude_m": alt, "points_inside": 0}
                found[key]["points_inside"] += 1
    return {"entered": list(found.values()), "airspaces_checked": len(spaces),
            "unsure_agl": sorted(unsure)[:50],
            "note": "horizontal inclusion and AMSL / FL limits checked (FL limits compared with the altitude as "
                    "given: strictly they use pressure altitude); AGL limits need the terrain height and are listed "
                    "as unsure; for study: official charts and NOTAMs rule"}
