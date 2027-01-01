"""
Sea trials from logged positions: NMEA 0183 sentences (RMC, VTG, GGA, HDT / HDG, RPM, with checksum checks) or GPX
tracks (engine/formats/geodata/gpx.py). The log becomes a time series of speed over ground, course and engine rpm when present;
steady RUNS are found where the course stays within a tolerance for a minimum time, and runs on reciprocal courses
are paired: the mean of the two speeds cancels a steady current (the classic speed-trial procedure). NMEA 2000 logs
are binary (CAN frames): they need canboat's analyzer to become text first.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date, datetime, time, timezone
from typing import Any

from engine.domains.engineering.naval import NavalError

KNOT = 1852 / 3600
MAX_LINES = 2_000_000


@dataclass
class Sample:
    t: float                    # seconds since the first sample
    sog: float | None = None    # knots
    cog: float | None = None    # degrees true
    lat: float | None = None
    lon: float | None = None
    rpm: float | None = None


def _checksum_ok(line: str) -> bool:
    if "*" not in line:
        return True
    body, _, given = line[1:].partition("*")
    value = 0
    for char in body:
        value ^= ord(char)
    try:
        return value == int(given[:2], 16)
    except ValueError:
        return False


def _coord(value: str, hemisphere: str) -> float | None:
    if not value:
        return None
    try:
        degrees_len = 2 if hemisphere in ("N", "S") else 3
        result = float(value[:degrees_len]) + float(value[degrees_len:]) / 60
    except ValueError:
        return None
    return -result if hemisphere in ("S", "W") else result


def _hms(text: str) -> time | None:
    try:
        seconds = float(text[4:])
        return time(int(text[:2]), int(text[2:4]), int(seconds), int(round((seconds % 1) * 1e6)) % 1_000_000)
    except (ValueError, IndexError):
        return None


def _float(text: str) -> float | None:
    try:
        return float(text) if text else None
    except ValueError:
        return None


def parse_nmea(text: str) -> dict:
    """Samples from NMEA 0183 text; bad checksums and unknown sentences are counted, not fatal."""
    samples: list[dict] = []
    stats = {"lines": 0, "bad_checksum": 0, "used": 0, "ignored": 0}
    current_date: date | None = None
    last: dict[str, Any] = {}
    for raw in text.splitlines()[:MAX_LINES]:
        line = raw.strip()
        start = line.find("$")
        if start < 0:
            continue
        line = line[start:]
        stats["lines"] += 1
        if not _checksum_ok(line):
            stats["bad_checksum"] += 1
            continue
        fields = line.split("*")[0].split(",")
        kind = fields[0][3:] if len(fields[0]) >= 6 else ""
        if kind == "RMC" and len(fields) >= 10:
            if fields[2] != "A":
                stats["ignored"] += 1
                continue
            moment = _hms(fields[1])
            if fields[9] and len(fields[9]) == 6:
                try:
                    current_date = date(2000 + int(fields[9][4:6]), int(fields[9][2:4]), int(fields[9][0:2]))
                except ValueError:
                    pass
            if moment is None:
                continue
            stamp = datetime.combine(current_date or date(2000, 1, 1), moment, tzinfo=timezone.utc)
            samples.append({"time": stamp, "sog": _float(fields[7]), "cog": _float(fields[8]),
                            "lat": _coord(fields[3], fields[4]), "lon": _coord(fields[5], fields[6]),
                            "rpm": last.get("rpm")})
            stats["used"] += 1
        elif kind == "VTG" and len(fields) >= 6 and samples:
            speed = _float(fields[5])
            if speed is not None and samples[-1]["sog"] is None:
                samples[-1]["sog"] = speed
            stats["used"] += 1
        elif kind == "RPM" and len(fields) >= 4:
            value = _float(fields[3])
            if value is not None and fields[1] == "E":
                last["rpm"] = value
                if samples:
                    samples[-1]["rpm"] = value
            stats["used"] += 1
        else:
            stats["ignored"] += 1
    if not samples:
        raise NavalError("no valid RMC sentence with a fix in the log (RMC gives time, position, speed and course)")
    first = samples[0]["time"]
    series = [Sample((s["time"] - first).total_seconds(), s["sog"], s["cog"], s["lat"], s["lon"], s["rpm"])
              for s in samples]
    return {"samples": series, "stats": stats, "start": first.isoformat()}


def _bearing(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dl = math.radians(lon2 - lon1)
    x = math.sin(dl) * math.cos(p2)
    y = math.cos(p1) * math.sin(p2) - math.sin(p1) * math.cos(p2) * math.cos(dl)
    return (math.degrees(math.atan2(x, y)) + 360) % 360


def from_gpx(data: bytes) -> dict:
    from engine.formats.geodata.gpx import read_gpx
    from engine.formats.geodata.measure import haversine_m

    geo = read_gpx(data)
    points = [p for track in geo.tracks for segment in track.segments for p in segment if p.time is not None]
    if len(points) < 3:
        raise NavalError("the GPX file has fewer than 3 timed track points")
    first = points[0].time
    series = []
    for previous, point in zip(points, points[1:]):
        dt = (point.time - previous.time).total_seconds()
        if dt <= 0:
            continue
        distance = haversine_m(previous.lat, previous.lon, point.lat, point.lon)
        speed = point.speed if point.speed is not None else distance / dt
        series.append(Sample((point.time - first).total_seconds(), speed / KNOT,
                             _bearing(previous.lat, previous.lon, point.lat, point.lon), point.lat, point.lon))
    return {"samples": series, "stats": {"points": len(points)}, "start": first.isoformat()}


def _angle_diff(a: float, b: float) -> float:
    return abs((a - b + 180) % 360 - 180)


def _circular_mean(values: list[float]) -> float:
    s = sum(math.sin(math.radians(v)) for v in values)
    c = sum(math.cos(math.radians(v)) for v in values)
    return (math.degrees(math.atan2(s, c)) + 360) % 360


def runs(samples: list[Sample], tolerance_deg: float = 15.0, min_seconds: float = 60.0,
         min_speed_kn: float = 1.0) -> dict:
    """Steady runs (course within tolerance of the run's mean for at least min_seconds) and reciprocal pairs."""
    usable = [s for s in samples if s.sog is not None and s.cog is not None and s.sog >= min_speed_kn]
    if len(usable) < 3:
        raise NavalError("too few samples with speed and course above the minimum speed")
    found, start = [], 0
    while start < len(usable):
        end = start + 1
        sin_sum = math.sin(math.radians(usable[start].cog))
        cos_sum = math.cos(math.radians(usable[start].cog))
        while end < len(usable):
            mean = (math.degrees(math.atan2(sin_sum, cos_sum)) + 360) % 360
            if _angle_diff(usable[end].cog, mean) > tolerance_deg:
                break
            if usable[end].t - usable[end - 1].t > 30:      # a gap in the log ends the run
                break
            sin_sum += math.sin(math.radians(usable[end].cog))
            cos_sum += math.cos(math.radians(usable[end].cog))
            end += 1
        chunk = usable[start:end]
        duration = chunk[-1].t - chunk[0].t
        if duration >= min_seconds and len(chunk) >= 3:
            speeds = [s.sog for s in chunk]
            rpms = [s.rpm for s in chunk if s.rpm is not None]
            mean_speed = sum(speeds) / len(speeds)
            found.append({"run": len(found) + 1, "start_s": chunk[0].t, "duration_s": duration,
                          "samples": len(chunk), "course_deg": _circular_mean([s.cog for s in chunk]),
                          "mean_sog_kn": mean_speed, "max_sog_kn": max(speeds),
                          "std_sog_kn": math.sqrt(sum((v - mean_speed) ** 2 for v in speeds) / len(speeds)),
                          "mean_rpm": sum(rpms) / len(rpms) if rpms else None})
        start = max(end, start + 1)
    pairs = []
    for i, first in enumerate(found):
        for second in found[i + 1:]:
            if _angle_diff(first["course_deg"], (second["course_deg"] + 180) % 360) <= tolerance_deg:
                both_rpm = first["mean_rpm"] is not None and second["mean_rpm"] is not None
                if both_rpm and abs(first["mean_rpm"] - second["mean_rpm"]) > 0.05 * max(first["mean_rpm"], 1):
                    continue
                pairs.append({"runs": [first["run"], second["run"]],
                              "speed_through_water_kn": (first["mean_sog_kn"] + second["mean_sog_kn"]) / 2,
                              "current_along_course_kn": (first["mean_sog_kn"] - second["mean_sog_kn"]) / 2,
                              "mean_rpm": ((first["mean_rpm"] + second["mean_rpm"]) / 2) if both_rpm else None})
                break
    overall = [s.sog for s in usable]
    return {"runs": found, "reciprocal_pairs": pairs, "max_sog_kn": max(overall),
            "mean_sog_kn": sum(overall) / len(overall), "duration_s": usable[-1].t - usable[0].t,
            "settings": {"course_tolerance_deg": tolerance_deg, "min_run_s": min_seconds,
                         "min_speed_kn": min_speed_kn},
            "note": "speed over ground from GNSS; reciprocal runs at the same rpm cancel a steady current; wind, "
                    "waves and loading of the day must be recorded with the results"}
