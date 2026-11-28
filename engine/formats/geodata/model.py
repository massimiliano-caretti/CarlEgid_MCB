"""
The common in-memory form of every geographic and sport file CarlEgid reads or writes.

GeoData holds:
  features   vector features in GeoJSON terms: a geometry kind (Point, LineString, Polygon and their Multi forms) with
             coordinates as (x, y) or (x, y, z) tuples, x = longitude and y = latitude in degrees (WGS84) unless
             `planar` is set (a projected shapefile: x / y in the units of its .prj), plus a properties dict;
  tracks     ordered point sequences with optional time / elevation / sensor values (GPX tracks and routes, KML
             gx:Track, FIT and TCX records, GeoJSON lines with per-coordinate times): the things that have a
             duration, a pace, an elevation profile;
  activity   for sport files (FIT, TCX): sport, laps and the device's own session totals, kept so a FIT -> TCX
             conversion keeps the laps.

Every reader bounds what it builds (MAX_POINTS coordinates in total) so a hostile file cannot exhaust memory.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

MAX_POINTS = 5_000_000              # coordinates in one file (all features and tracks together)
MAX_FEATURES = 500_000

GEOMETRY_KINDS = ("Point", "MultiPoint", "LineString", "MultiLineString", "Polygon", "MultiPolygon")


class GeoError(ValueError):
    """The file cannot be read or written (the text says why)."""


@dataclass
class TrackPoint:
    lat: float
    lon: float
    ele: float | None = None
    time: datetime | None = None            # timezone-aware (UTC) when the file says so
    heart_rate: float | None = None         # bpm
    cadence: float | None = None            # rpm (steps per minute / 2 for running in FIT)
    power: float | None = None              # W
    speed: float | None = None              # m/s as recorded by the device
    distance: float | None = None           # m from the start as recorded by the device
    temperature: float | None = None        # degrees C


@dataclass
class Track:
    name: str = ""
    kind: str = "track"                     # track | route
    segments: list[list[TrackPoint]] = field(default_factory=list)
    properties: dict = field(default_factory=dict)

    @property
    def points(self) -> list[TrackPoint]:
        return [p for segment in self.segments for p in segment]


@dataclass
class Feature:
    kind: str                               # one of GEOMETRY_KINDS
    coords: object                          # nested lists of (x, y[, z]) tuples, as GeoJSON nests them
    properties: dict = field(default_factory=dict)

    @property
    def name(self) -> str:
        for key in ("name", "Name", "NAME", "title", "label"):
            value = self.properties.get(key)
            if value not in (None, ""):
                return str(value)
        return ""


@dataclass
class Lap:
    start: datetime | None = None
    elapsed_s: float | None = None
    timer_s: float | None = None
    distance_m: float | None = None
    calories: float | None = None
    avg_speed: float | None = None
    max_speed: float | None = None
    avg_heart_rate: float | None = None
    max_heart_rate: float | None = None
    avg_cadence: float | None = None
    avg_power: float | None = None
    max_power: float | None = None
    ascent_m: float | None = None
    descent_m: float | None = None
    intensity: str = ""
    trigger: str = ""


@dataclass
class Activity:
    sport: str = ""
    sub_sport: str = ""
    start: datetime | None = None
    laps: list[Lap] = field(default_factory=list)
    session: Lap | None = None                      # the device's own totals for the whole activity, when present
    samples: list[TrackPoint] = field(default_factory=list)   # every record in time order (lat / lon None indoors)
    device: str = ""
    notes: list[str] = field(default_factory=list)  # what the reader skipped or could not check


@dataclass
class GeoData:
    source_format: str = ""
    name: str = ""
    features: list[Feature] = field(default_factory=list)
    tracks: list[Track] = field(default_factory=list)
    activity: Activity | None = None
    crs: str = ""                           # name of the coordinate reference system when the file states one
    crs_wkt: str = ""                       # its WKT (a shapefile's .prj), kept for writing projected data back
    planar: bool = False                    # coordinates are projected (not longitude / latitude)
    notes: list[str] = field(default_factory=list)

    def point_count(self) -> int:
        return sum(count_coords(f.coords) for f in self.features) + sum(len(t.points) for t in self.tracks)


def count_coords(coords) -> int:
    if not coords:
        return 0
    if isinstance(coords, tuple):
        return 1
    return sum(count_coords(c) for c in coords)


def iter_coords(coords):
    """Every (x, y[, z]) tuple inside nested coordinates."""
    if not coords:
        return
    if isinstance(coords, tuple):
        yield coords
        return
    for item in coords:
        yield from iter_coords(item)


class PointBudget:
    """Counts the coordinates a reader builds and stops it past the limit."""

    def __init__(self, limit: int = MAX_POINTS):
        self.limit = limit
        self.used = 0

    def take(self, count: int = 1) -> None:
        self.used += count
        if self.used > self.limit:
            raise GeoError(f"too many coordinates (more than {self.limit:,})")


def number(value) -> float | None:
    """A float from text or a number; None for empty, invalid or non-finite values."""
    if value is None:
        return None
    try:
        result = float(str(value).strip()) if not isinstance(value, (int, float)) else float(value)
    except (ValueError, OverflowError):            # OverflowError: a JSON integer of hundreds of digits
        return None
    if result != result or result in (float("inf"), float("-inf")):
        return None
    return result
