"""
Historical borders from the historical-basemaps data set (https://github.com/aourednik/historical-basemaps, GPL-3.0):
one GeoJSON snapshot of the world's polities per year (world_bc123000.geojson ... world_1500.geojson ... world_2010
.geojson), each feature with NAME, SUBJECTO (the power it belonged to), PARTOF and BORDERPRECISION (the data set's
own precision grade: 1 approximate ... 3 precise).

NOTHING is downloaded: the user clones or downloads the repository (its geojson folder) into history.basemaps_dir;
until then every call answers with the instructions (DOWNLOAD_HINT). The snapshots are years, not continuous time:
a request for 1453 uses the latest snapshot not after it (or the first one when the year is earlier than all), and
the answer always names the snapshot used and the precision of the borders.

Computed here: the snapshots available, the polities of a snapshot (optionally inside a box), the polity at a place
(point in polygon, holes respected), and a map preview drawn by engine/formats/geodata/render.py with the polities labelled at
the centre of their largest ring (equirectangular projection, no tiles).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from engine.formats.geodata.model import Feature, GeoData

SNAPSHOT = re.compile(r"^world_(bc)?(\d+)\.geojson$", re.IGNORECASE)
MAX_LABELS = 25
DOWNLOAD_HINT = ("The historical-basemaps data is not in {folder}. Ask the user to download it (GPL-3.0, a "
                 "repository of about 160 MB): `git clone --depth 1 https://github.com/aourednik/historical-basemaps \"{folder}\"` (or the "
                 "ZIP from the same page, unpacked there). CarlEgid never downloads it by itself.")


class BasemapError(ValueError):
    """The snapshot cannot be used (the text says why)."""


@dataclass(frozen=True)
class Snapshot:
    year: int                                 # historical year, negative = BC: "bc2000" -> -2000 (no year 0)
    path: Path

    @property
    def label(self) -> str:
        return f"{-self.year} BC" if self.year < 0 else str(self.year)


def snapshots(folder: Path) -> list[Snapshot]:
    """Every world_<year>.geojson under the folder (also in its geojson/ subfolder), by year."""
    found = {}
    for base in (folder, folder / "geojson"):
        if base.is_dir():
            for path in base.iterdir():
                match = SNAPSHOT.match(path.name)
                if match:
                    year = int(match.group(2)) * (-1 if match.group(1) else 1)
                    found.setdefault(year, Snapshot(year, path))
    return [found[year] for year in sorted(found)]


def choose(folder: Path, year: int) -> Snapshot:
    available = snapshots(folder)
    if not available:
        raise BasemapError(DOWNLOAD_HINT.format(folder=folder))
    before = [s for s in available if s.year <= year]
    return before[-1] if before else available[0]


def load(snapshot: Snapshot, max_bytes: int = 256 * 1024 * 1024) -> GeoData:
    from engine.formats.geodata.files import read_geo

    return read_geo(snapshot.path, max_bytes=max_bytes)


# --------------------------------------------------------------------------- #
# Geometry (degrees, plain: good enough for "which polity contains this place")
# --------------------------------------------------------------------------- #

def _polygons(feature: Feature) -> list:
    if feature.kind == "Polygon":
        return [feature.coords]
    if feature.kind == "MultiPolygon":
        return list(feature.coords)
    return []


def _in_ring(x: float, y: float, ring) -> bool:
    inside = False
    count = len(ring)
    for i in range(count):
        x1, y1 = ring[i][0], ring[i][1]
        x2, y2 = ring[i - 1][0], ring[i - 1][1]
        if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / ((y2 - y1) or 1e-300) + x1:
            inside = not inside
    return inside


def contains(feature: Feature, lon: float, lat: float) -> bool:
    for polygon in _polygons(feature):
        if polygon and _in_ring(lon, lat, polygon[0]) and not any(_in_ring(lon, lat, hole) for hole in polygon[1:]):
            return True
    return False


def _ring_area_centroid(ring) -> tuple[float, float, float]:
    area = cx = cy = 0.0
    for i in range(len(ring)):
        x1, y1 = ring[i - 1][0], ring[i - 1][1]
        x2, y2 = ring[i][0], ring[i][1]
        cross = x1 * y2 - x2 * y1
        area += cross
        cx += (x1 + x2) * cross
        cy += (y1 + y2) * cross
    if abs(area) < 1e-12:
        xs, ys = [p[0] for p in ring], [p[1] for p in ring]
        return 0.0, sum(xs) / max(len(xs), 1), sum(ys) / max(len(ys), 1)
    return abs(area) / 2, cx / (3 * area), cy / (3 * area)


def label_point(feature: Feature) -> tuple[float, float, float] | None:
    """(area, lon, lat) of the centre of the largest outer ring."""
    best = None
    for polygon in _polygons(feature):
        if polygon and len(polygon[0]) >= 3:
            area, x, y = _ring_area_centroid(polygon[0])
            if best is None or area > best[0]:
                best = (area, x, y)
    return best


def _bbox(feature: Feature) -> tuple[float, float, float, float] | None:
    xs, ys = [], []
    for polygon in _polygons(feature):
        for ring in polygon:
            xs += [p[0] for p in ring]
            ys += [p[1] for p in ring]
    return (min(xs), min(ys), max(xs), max(ys)) if xs else None


def intersects(feature: Feature, box: tuple[float, float, float, float]) -> bool:
    own = _bbox(feature)
    return own is not None and not (own[2] < box[0] or own[0] > box[2] or own[3] < box[1] or own[1] > box[3])


# --------------------------------------------------------------------------- #
# Queries
# --------------------------------------------------------------------------- #

def describe_feature(feature: Feature) -> str:
    props = feature.properties
    parts = [str(props.get("NAME") or feature.name or "(unnamed)")]
    if props.get("SUBJECTO") and props.get("SUBJECTO") != props.get("NAME"):
        parts.append(f"subject to {props['SUBJECTO']}")
    if props.get("PARTOF") and props.get("PARTOF") not in (props.get("NAME"), props.get("SUBJECTO")):
        parts.append(f"part of {props['PARTOF']}")
    if props.get("BORDERPRECISION") not in (None, ""):
        parts.append(f"border precision {props['BORDERPRECISION']}")
    return ", ".join(parts)


def polities(data: GeoData, box: tuple[float, float, float, float] | None = None,
             names: list[str] | None = None) -> list[Feature]:
    wanted = {n.strip().lower() for n in names or [] if n.strip()}
    result = []
    for feature in data.features:
        if not _polygons(feature):
            continue
        name = str(feature.properties.get("NAME") or feature.name or "").lower()
        if wanted and not any(w in name for w in wanted):
            continue
        if box is not None and not intersects(feature, box):
            continue
        result.append(feature)
    return result


def at_place(data: GeoData, lon: float, lat: float) -> list[Feature]:
    return [feature for feature in data.features if contains(feature, lon, lat)]


def map_data(features: list[Feature], title: str) -> GeoData:
    """The polities plus one named point per largest polities (the labels of the preview)."""
    labelled = sorted(((label_point(f), f) for f in features), key=lambda item: -(item[0] or (0,))[0])
    points = [Feature("Point", (point[1], point[2]), {"name": str(f.properties.get("NAME") or f.name)})
              for point, f in labelled[:MAX_LABELS] if point is not None and (f.properties.get("NAME") or f.name)]
    return GeoData(source_format="GeoJSON", name=title, features=list(features) + points)
