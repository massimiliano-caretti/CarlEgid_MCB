from __future__ import annotations

import math

EARTH_RADIUS_M = 6_371_000.0
UNITS = {"km": 1000.0, "m": 1.0}

Point = tuple[float, float]       # (latitude, longitude) in degrees


def haversine(a: Point, b: Point, *, unit: str = "km") -> float:
    """Great-circle distance between two points, in kilometres (unit="km", default) or metres (unit="m")."""
    if unit not in UNITS:
        raise ValueError(f"unknown unit {unit!r} (use 'km' or 'm')")
    lat1, lon1, lat2, lon2 = map(math.radians, (*a, *b))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 2 * EARTH_RADIUS_M * math.asin(math.sqrt(h)) / UNITS[unit]


def bearing(a: Point, b: Point) -> float:
    """Initial bearing from a to b, degrees 0-360."""
    lat1, lon1, lat2, lon2 = map(math.radians, (*a, *b))
    x = math.sin(lon2 - lon1) * math.cos(lat2)
    y = math.cos(lat1) * math.sin(lat2) - math.sin(lat1) * math.cos(lat2) * math.cos(lon2 - lon1)
    return (math.degrees(math.atan2(x, y)) + 360) % 360
