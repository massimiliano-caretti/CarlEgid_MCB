"""
Measurements: lengths (haversine on a sphere of the mean Earth radius, or plain Euclidean for projected data), elevation
gain and loss, durations, moving time, bounding boxes, polygon areas, and the time parsing / formatting the readers share.

Haversine is accurate to about 0.5 % against the ellipsoid, which is far below the GPS noise of a recorded track.
Elevation gain is the plain sum of the climbs between consecutive points (what the file says, no smoothing): devices
that smooth report their own total, which the activity summary shows next to it when present.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timezone

from engine.formats.geodata.model import Feature, GeoData, Track, TrackPoint, iter_coords

EARTH_RADIUS_M = 6_371_008.8
MOVING_SPEED_MS = 0.5               # below this speed between two points the time counts as stopped


def haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * EARTH_RADIUS_M * math.asin(min(1.0, math.sqrt(a)))


def segment_m(a, b, planar: bool = False) -> float:
    """Distance between two (x, y[, z]) coordinates: x = longitude, y = latitude unless planar."""
    if planar:
        return math.hypot(b[0] - a[0], b[1] - a[1])
    return haversine_m(a[1], a[0], b[1], b[0])


def line_length(coords, planar: bool = False) -> float:
    return sum(segment_m(coords[i - 1], coords[i], planar) for i in range(1, len(coords)))


def climbs(values) -> tuple[float, float]:
    """(gain, loss) of a sequence of elevations (None skipped)."""
    gain = loss = 0.0
    last = None
    for value in values:
        if value is None:
            continue
        if last is not None:
            step = value - last
            if step > 0:
                gain += step
            else:
                loss -= step
        last = value
    return gain, loss


def ring_area_m2(ring, planar: bool = False) -> float:
    """Area of a closed ring (shoelace; geographic rings in a local equal-area approximation around their centre)."""
    if len(ring) < 3:
        return 0.0
    if planar:
        xs, ys = [p[0] for p in ring], [p[1] for p in ring]
    else:
        lat0 = math.radians(sum(p[1] for p in ring) / len(ring))
        xs = [math.radians(p[0]) * EARTH_RADIUS_M * math.cos(lat0) for p in ring]
        ys = [math.radians(p[1]) * EARTH_RADIUS_M for p in ring]
    total = sum(xs[i - 1] * ys[i] - xs[i] * ys[i - 1] for i in range(len(xs)))
    return abs(total) / 2


def signed_area(ring) -> float:
    """Shoelace area in coordinate units, positive for counter-clockwise rings."""
    return sum(ring[i - 1][0] * ring[i][1] - ring[i][0] * ring[i - 1][1] for i in range(len(ring))) / 2


@dataclass
class TrackStats:
    points: int = 0
    length_m: float = 0.0
    gain_m: float | None = None
    loss_m: float | None = None
    min_ele: float | None = None
    max_ele: float | None = None
    start: datetime | None = None
    end: datetime | None = None
    duration_s: float | None = None
    moving_s: float | None = None
    max_speed: float | None = None          # m/s, from positions and times (spikes of one sample included)


def track_stats(track: Track) -> TrackStats:
    stats = TrackStats()
    eles: list[float] = []
    moving = 0.0
    speeds: list[float] = []
    for segment in track.segments:
        stats.points += len(segment)
        for i, point in enumerate(segment):
            if point.ele is not None:
                eles.append(point.ele)
            if i == 0:
                continue
            prev = segment[i - 1]
            step = haversine_m(prev.lat, prev.lon, point.lat, point.lon)
            stats.length_m += step
            if prev.time and point.time:
                dt = (point.time - prev.time).total_seconds()
                if dt > 0 and step / dt >= MOVING_SPEED_MS:
                    moving += dt
                if dt > 0:
                    speeds.append(step / dt)
    if eles:
        stats.gain_m, stats.loss_m = 0.0, 0.0
        for segment in track.segments:
            gain, loss = climbs(p.ele for p in segment)
            stats.gain_m += gain
            stats.loss_m += loss
        stats.min_ele, stats.max_ele = min(eles), max(eles)
    times = [p.time for p in track.points if p.time is not None]
    if times:
        stats.start, stats.end = min(times), max(times)
        stats.duration_s = (stats.end - stats.start).total_seconds()
        stats.moving_s = moving
        stats.max_speed = max(speeds) if speeds else None
    return stats


def feature_length(feature: Feature, planar: bool = False) -> float:
    if feature.kind == "LineString":
        return line_length(feature.coords, planar)
    if feature.kind in ("MultiLineString", "Polygon"):
        return sum(line_length(part, planar) for part in feature.coords)
    if feature.kind == "MultiPolygon":
        return sum(line_length(ring, planar) for polygon in feature.coords for ring in polygon)
    return 0.0


def feature_area(feature: Feature, planar: bool = False) -> float:
    polygons = [feature.coords] if feature.kind == "Polygon" else feature.coords if feature.kind == "MultiPolygon" else []
    total = 0.0
    for polygon in polygons:
        if polygon:
            total += ring_area_m2(polygon[0], planar) - sum(ring_area_m2(hole, planar) for hole in polygon[1:])
    return max(0.0, total)


def bbox(data: GeoData) -> tuple[float, float, float, float] | None:
    """(min x, min y, max x, max y) of everything in the file; None when it has no coordinates."""
    xs: list[float] = []
    ys: list[float] = []
    for feature in data.features:
        for c in iter_coords(feature.coords):
            xs.append(c[0])
            ys.append(c[1])
    for track in data.tracks:
        for p in track.points:
            xs.append(p.lon)
            ys.append(p.lat)
    if not xs:
        return None
    return min(xs), min(ys), max(xs), max(ys)


def track_points_as_coords(points: list[TrackPoint]) -> list[tuple]:
    return [(p.lon, p.lat, p.ele) if p.ele is not None else (p.lon, p.lat) for p in points]


# --------------------------------------------------------------------------- #
# Time and number formatting shared by the readers and the descriptions
# --------------------------------------------------------------------------- #

def parse_time(text: str | None) -> datetime | None:
    """ISO 8601 time (Z or an offset; naive times are taken as UTC); None when absent or invalid."""
    if not text:
        return None
    value = text.strip()
    if value.endswith(("Z", "z")):
        value = value[:-1] + "+00:00"
    try:
        result = datetime.fromisoformat(value)
    except ValueError:
        return None
    return result if result.tzinfo else result.replace(tzinfo=timezone.utc)


def iso(moment: datetime) -> str:
    """UTC ISO 8601 with a Z, the form GPX / TCX / KML readers expect."""
    moment = moment.astimezone(timezone.utc) if moment.tzinfo else moment
    text = moment.replace(tzinfo=None).isoformat()
    return text + "Z"


def fmt_duration(seconds: float | None) -> str:
    if seconds is None:
        return "-"
    seconds = int(round(seconds))
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours}:{minutes:02d}:{secs:02d}" if hours else f"{minutes}:{secs:02d}"


def fmt_distance(metres: float | None) -> str:
    if metres is None:
        return "-"
    return f"{metres / 1000:.2f} km" if metres >= 1000 else f"{metres:.0f} m"


def fmt_pace(speed_ms: float | None) -> str:
    """min:ss per km from m/s."""
    if not speed_ms or speed_ms <= 0:
        return "-"
    return fmt_duration(1000 / speed_ms) + " /km"


def fmt_coord(value: float) -> str:
    return f"{value:.6f}".rstrip("0").rstrip(".")
