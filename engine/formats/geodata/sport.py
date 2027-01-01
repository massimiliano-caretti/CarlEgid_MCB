"""
Sport files: FIT (engine/formats/geodata/fit.py) and TCX (Garmin Training Center XML) read into GeoData with an Activity,
the activity summary, the charts, and the TCX writer.

  read_fit_file(path)      records -> samples (position, elevation, heart rate, cadence, power, speed, distance,
                           temperature) and a track of the positioned ones; lap and session messages -> laps and the
                           device's totals; sport / device from session, sport and file_id messages; CRC and skipped
                           developer fields reported in the notes
  read_tcx(bytes)          Activities / Activity / Lap / Track / Trackpoint (and Courses) with the ActivityExtension
                           v2 (speed, watts, run cadence); several activities: the first is the activity, the others
                           become tracks
  summary(data)            distance, times, speed / pace, heart rate, power, cadence, climb, calories, laps: the
                           device's totals when it wrote them, else computed from the samples
  activity_charts(data)    a PNG with elevation, heart rate, speed or pace, power and cadence against distance (or time)
  write_tcx(data)          TCX v2 with laps (the activity's, or one per track) and the sensor values; needs times
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from engine.formats.geodata import measure
from engine.formats.geodata.model import Activity, GeoData, GeoError, Lap, PointBudget, Track, TrackPoint, number
from engine.formats.geodata.xmlutil import child, children, descendants, local, parse, path_text, tag, text_of

SPORT_SUFFIXES = (".fit", ".tcx")
PACE_SPORTS = {"running", "walking", "hiking", "mountaineering", "trail", "snowshoeing", "floor_climbing"}
MAX_CHART_POINTS = 4000


def is_sport_file(path: Path) -> bool:
    """A .tcx, or a .fit that starts with the FIT header (astronomy FITS files sometimes end in .fit too)."""
    from engine.formats.geodata.fit import is_fit_bytes

    path = Path(path)
    suffix = path.suffix.lower()
    if suffix == ".tcx":
        return True
    if suffix != ".fit":
        return False
    try:
        with path.open("rb") as handle:
            return is_fit_bytes(handle.read(12))
    except OSError:
        return False


# --------------------------------------------------------------------------- #
# FIT
# --------------------------------------------------------------------------- #

def read_fit_file(path: Path, budget: PointBudget | None = None) -> GeoData:
    from engine.formats.geodata.fit import parse_fit

    budget = budget or PointBudget()
    fit = parse_fit(Path(path).read_bytes())
    activity = Activity(notes=list(fit.notes))
    file_id = next(iter(fit.of("file_id")), None)
    if file_id is not None:
        maker = file_id.fields.get("manufacturer")
        product = file_id.fields.get("product_name") or file_id.fields.get("product")
        activity.device = " ".join(str(v) for v in (maker, f"product {product}" if product is not None else None) if v)
    for record in fit.of("record"):
        f = record.fields
        budget.take()
        activity.samples.append(TrackPoint(
            lat=f.get("position_lat"), lon=f.get("position_long"),
            ele=f.get("enhanced_altitude", f.get("altitude")), time=f.get("timestamp"),
            heart_rate=f.get("heart_rate"), cadence=f.get("cadence"), power=f.get("power"),
            speed=f.get("enhanced_speed", f.get("speed")), distance=f.get("distance"), temperature=f.get("temperature")))
    activity.laps = [_fit_lap(m.fields) for m in fit.of("lap")]
    sessions = fit.of("session")
    if sessions:
        activity.session = _fit_lap(sessions[0].fields)
        activity.sport = str(sessions[0].fields.get("sport") or "")
        activity.sub_sport = str(sessions[0].fields.get("sub_sport") or "")
        if len(sessions) > 1:
            activity.notes.append(f"{len(sessions)} sessions (multisport): the totals shown are the first session's")
    sport_message = next(iter(fit.of("sport")), None)
    if not activity.sport and sport_message is not None:
        activity.sport = str(sport_message.fields.get("sport") or "")
        activity.sub_sport = str(sport_message.fields.get("sub_sport") or "")
    if not activity.sport and fit.of("lap"):
        activity.sport = str(fit.of("lap")[0].fields.get("sport") or "")
    times = [s.time for s in activity.samples if s.time]
    activity.start = (activity.session.start if activity.session and activity.session.start else
                      min(times) if times else None)
    if fit.developer_fields:
        activity.notes.append(f"{fit.developer_fields} developer field values skipped (app-specific data)")
    data = GeoData(source_format=f"FIT (protocol {fit.protocol}, profile {fit.profile})", activity=activity)
    data.notes.append("CRC checked: " + ("valid" if fit.crc_ok and fit.header_crc_ok else "MISMATCH"))
    if fit.chained > 1:
        data.notes.append(f"{fit.chained} chained FIT files read")
    counts: dict[str, int] = {}
    for message in fit.messages:
        counts[message.name] = counts.get(message.name, 0) + 1
    data.notes.append("messages: " + ", ".join(f"{name} {n}" for name, n in sorted(counts.items(), key=lambda x: -x[1])[:10]))
    _track_from_samples(data)
    return data


def _fit_lap(f: dict) -> Lap:
    return Lap(start=f.get("start_time") or f.get("timestamp"), elapsed_s=f.get("total_elapsed_time"),
               timer_s=f.get("total_timer_time"), distance_m=f.get("total_distance"), calories=f.get("total_calories"),
               avg_speed=f.get("enhanced_avg_speed", f.get("avg_speed")),
               max_speed=f.get("enhanced_max_speed", f.get("max_speed")),
               avg_heart_rate=f.get("avg_heart_rate"), max_heart_rate=f.get("max_heart_rate"),
               avg_cadence=f.get("avg_cadence"), avg_power=f.get("avg_power"), max_power=f.get("max_power"),
               ascent_m=f.get("total_ascent"), descent_m=f.get("total_descent"),
               intensity=str(f.get("intensity") or ""), trigger=str(f.get("lap_trigger") or ""))


def _track_from_samples(data: GeoData) -> None:
    activity = data.activity
    positioned = [s for s in activity.samples if s.lat is not None and s.lon is not None]
    if positioned:
        name = " ".join(v for v in (activity.sport, activity.start.date().isoformat() if activity.start else "") if v)
        data.tracks.append(Track(name=name or "activity", segments=[positioned],
                                 properties={"type": activity.sport} if activity.sport else {}))
    elif activity.samples:
        data.notes.append("no GPS positions (indoor activity): no track or map, only the charts")


# --------------------------------------------------------------------------- #
# TCX
# --------------------------------------------------------------------------- #

TCX_SPORTS = {"running": "Running", "biking": "Biking", "cycling": "Biking", "e_biking": "Biking"}
TCX_TRIGGERS = {"manual": "Manual", "distance": "Distance", "time": "Time", "position_start": "Location",
                "position_lap": "Location", "position_waypoint": "Location", "position_marked": "Location",
                "heartrate": "HeartRate", "heart_rate": "HeartRate"}


def read_tcx(data: bytes, budget: PointBudget | None = None) -> GeoData:
    budget = budget or PointBudget()
    root = parse(data, "TCX")
    if local(root.tag) != "TrainingCenterDatabase":
        raise GeoError(f"not a TCX file (root element <{local(root.tag)}>)")
    result = GeoData(source_format="TCX")
    activities = list(descendants(root, "Activity"))
    for index, element in enumerate(activities):
        sport = (element.get("Sport") or "").lower()
        sport = "cycling" if sport == "biking" else sport
        activity = Activity(sport=sport, start=measure.parse_time(text_of(element, "Id")))
        creator = child(element, "Creator")
        if creator is not None:
            activity.device = text_of(creator, "Name")
        for lap_element in children(element, "Lap"):
            lap = Lap(start=measure.parse_time(lap_element.get("StartTime")),
                      timer_s=number(text_of(lap_element, "TotalTimeSeconds")),
                      distance_m=number(text_of(lap_element, "DistanceMeters")),
                      max_speed=number(text_of(lap_element, "MaximumSpeed")),
                      calories=number(text_of(lap_element, "Calories")),
                      avg_heart_rate=number(path_text(lap_element, "AverageHeartRateBpm", "Value")),
                      max_heart_rate=number(path_text(lap_element, "MaximumHeartRateBpm", "Value")),
                      avg_cadence=number(text_of(lap_element, "Cadence")),
                      intensity=text_of(lap_element, "Intensity").lower(),
                      trigger=text_of(lap_element, "TriggerMethod").lower())
            lx = next(descendants(lap_element, "LX"), None)
            if lx is not None:
                lap.avg_speed = number(text_of(lx, "AvgSpeed"))
                lap.avg_power = number(text_of(lx, "AvgWatts"))
                lap.max_power = number(text_of(lx, "MaxWatts"))
            activity.laps.append(lap)
            for track in children(lap_element, "Track"):
                activity.samples += [_tcx_point(p, budget) for p in children(track, "Trackpoint")]
        if index == 0:
            result.activity = activity
            _track_from_samples(result)
        else:
            positioned = [s for s in activity.samples if s.lat is not None and s.lon is not None]
            if positioned:
                result.tracks.append(Track(name=f"{activity.sport} {activity.start.date() if activity.start else ''}".strip(),
                                           segments=[positioned]))
    if len(activities) > 1:
        result.notes.append(f"{len(activities)} activities: the first is summarised, the others are listed as tracks")
    for course in descendants(root, "Course"):
        points = [_tcx_point(p, budget) for track in children(course, "Track") for p in children(track, "Trackpoint")]
        positioned = [p for p in points if p.lat is not None and p.lon is not None]
        if positioned:
            result.tracks.append(Track(name=text_of(course, "Name"), kind="route", segments=[positioned]))
    return result


def _tcx_point(element, budget: PointBudget) -> TrackPoint:
    budget.take()
    position = child(element, "Position")
    lat = number(text_of(position, "LatitudeDegrees")) if position is not None else None
    lon = number(text_of(position, "LongitudeDegrees")) if position is not None else None
    point = TrackPoint(lat=lat, lon=lon, ele=number(text_of(element, "AltitudeMeters")),
                       time=measure.parse_time(text_of(element, "Time")),
                       distance=number(text_of(element, "DistanceMeters")),
                       heart_rate=number(path_text(element, "HeartRateBpm", "Value")),
                       cadence=number(text_of(element, "Cadence")))
    tpx = next(descendants(element, "TPX"), None)
    if tpx is not None:
        point.speed = number(text_of(tpx, "Speed"))
        point.power = number(text_of(tpx, "Watts"))
        if point.cadence is None:
            point.cadence = number(text_of(tpx, "RunCadence"))
    return point


def write_tcx(data: GeoData) -> tuple[bytes, list[str]]:
    """TCX v2 bytes and notes. The activity's laps when there is one, else one lap per track (times required)."""
    notes: list[str] = []
    if data.activity is not None and data.activity.samples:
        activity = data.activity
        samples = [s for s in activity.samples if s.time]
        if not samples:
            raise GeoError("TCX needs times on the samples: this activity has none (write GPX, GeoJSON or KML instead)")
        laps = _split_laps(samples, activity.laps) if activity.laps else [(None, samples)]
        sport, start = activity.sport, activity.start or samples[0].time
    else:
        tracks = [t for t in data.tracks if any(p.time for p in t.points)]
        if not tracks:
            raise GeoError("TCX is an activity format and needs times on the points: this data has none "
                           "(write GPX, GeoJSON or KML instead)")
        if len(tracks) < len(data.tracks):
            notes.append(f"{len(data.tracks) - len(tracks)} track(s) without times left out")
        laps = [(None, [p for p in t.points if p.time]) for t in tracks]
        sport = str(tracks[0].properties.get("type") or "")
        start = min(p.time for _, points in laps for p in points)
    if data.features:
        notes.append(f"{len(data.features)} feature(s) (waypoints, lines, polygons) not written: TCX holds activities")
    tcx_sport = TCX_SPORTS.get(sport.lower(), "Other") if sport else "Other"
    parts = ['<?xml version="1.0" encoding="UTF-8"?>\n'
             '<TrainingCenterDatabase xmlns="http://www.garmin.com/xmlschemas/TrainingCenterDatabase/v2" '
             'xmlns:ns3="http://www.garmin.com/xmlschemas/ActivityExtension/v2" '
             'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">\n'
             f' <Activities>\n  <Activity Sport="{tcx_sport}">\n   {tag("Id", measure.iso(start))}\n']
    for lap, points in laps:
        if not points:
            continue
        parts.append(_tcx_lap(lap, points))
    parts.append("  </Activity>\n </Activities>\n</TrainingCenterDatabase>\n")
    return "".join(parts).encode("utf-8"), notes


def _split_laps(samples: list[TrackPoint], laps: list[Lap]) -> list[tuple[Lap, list[TrackPoint]]]:
    starts = [lap.start for lap in laps]
    if any(s is None for s in starts):
        return [(laps[0], samples)]
    result = []
    for index, lap in enumerate(laps):
        end = starts[index + 1] if index + 1 < len(laps) else None
        result.append((lap, [s for s in samples if s.time >= lap.start and (end is None or s.time < end)]))
    return result


def _distances(points: list[TrackPoint]) -> list[float | None]:
    """Distance from the start for each point: the device's, else accumulated haversine."""
    if all(p.distance is not None for p in points):
        return [p.distance for p in points]
    total, last, result = 0.0, None, []
    for p in points:
        if p.lat is not None and p.lon is not None:
            if last is not None:
                total += measure.haversine_m(last.lat, last.lon, p.lat, p.lon)
            last = p
            result.append(total)
        else:
            result.append(None)
    return result


def _tcx_lap(lap: Lap | None, points: list[TrackPoint]) -> str:
    distances = _distances(points)
    known = [d for d in distances if d is not None]
    computed_distance = (known[-1] - known[0]) if len(known) > 1 else 0.0
    duration = (points[-1].time - points[0].time).total_seconds()
    timer = lap.timer_s if lap and lap.timer_s is not None else duration
    distance = lap.distance_m if lap and lap.distance_m is not None else computed_distance
    hrs = [p.heart_rate for p in points if p.heart_rate is not None]
    start = lap.start if lap and lap.start else points[0].time
    body = [tag("TotalTimeSeconds", f"{timer:.1f}"), tag("DistanceMeters", f"{distance:.1f}")]
    speeds = [p.speed for p in points if p.speed is not None]
    max_speed = lap.max_speed if lap and lap.max_speed is not None else (max(speeds) if speeds else None)
    if max_speed is not None:
        body.append(tag("MaximumSpeed", f"{max_speed:.3f}"))
    body.append(tag("Calories", int(round(lap.calories)) if lap and lap.calories is not None else 0))
    avg_hr = lap.avg_heart_rate if lap and lap.avg_heart_rate is not None else (sum(hrs) / len(hrs) if hrs else None)
    max_hr = lap.max_heart_rate if lap and lap.max_heart_rate is not None else (max(hrs) if hrs else None)
    if avg_hr is not None:
        body.append(f"<AverageHeartRateBpm>{tag('Value', int(round(avg_hr)))}</AverageHeartRateBpm>")
    if max_hr is not None:
        body.append(f"<MaximumHeartRateBpm>{tag('Value', int(round(max_hr)))}</MaximumHeartRateBpm>")
    body.append(tag("Intensity", "Resting" if lap and lap.intensity in ("rest", "resting") else "Active"))
    if lap and lap.avg_cadence is not None:
        body.append(tag("Cadence", min(254, int(round(lap.avg_cadence)))))
    body.append(tag("TriggerMethod", TCX_TRIGGERS.get(lap.trigger, "Manual") if lap else "Manual"))
    body.append("<Track>")
    for point, dist in zip(points, distances):
        body.append(_trackpoint(point, dist))
    body.append("</Track>")
    if lap and (lap.avg_speed is not None or lap.avg_power is not None):
        lx = (tag("ns3:AvgSpeed", f"{lap.avg_speed:.3f}") if lap.avg_speed is not None else "") + \
             (tag("ns3:AvgWatts", int(round(lap.avg_power))) if lap.avg_power is not None else "")
        body.append(f"<Extensions><ns3:LX>{lx}</ns3:LX></Extensions>")
    return f'   <Lap StartTime="{measure.iso(start)}">' + "".join(body) + "</Lap>\n"


def _trackpoint(p: TrackPoint, distance: float | None) -> str:
    inner = [tag("Time", measure.iso(p.time))]
    if p.lat is not None and p.lon is not None:
        inner.append(f"<Position>{tag('LatitudeDegrees', measure.fmt_coord(p.lat))}"
                     f"{tag('LongitudeDegrees', measure.fmt_coord(p.lon))}</Position>")
    if p.ele is not None:
        inner.append(tag("AltitudeMeters", f"{p.ele:.2f}"))
    if distance is not None:
        inner.append(tag("DistanceMeters", f"{distance:.2f}"))
    if p.heart_rate is not None:
        inner.append(f"<HeartRateBpm>{tag('Value', int(round(p.heart_rate)))}</HeartRateBpm>")
    if p.cadence is not None:
        inner.append(tag("Cadence", min(254, int(round(p.cadence)))))
    tpx = (tag("ns3:Speed", f"{p.speed:.3f}") if p.speed is not None else "") + \
          (tag("ns3:Watts", int(round(p.power))) if p.power is not None else "")
    if tpx:
        inner.append(f"<Extensions><ns3:TPX>{tpx}</ns3:TPX></Extensions>")
    return "<Trackpoint>" + "".join(inner) + "</Trackpoint>"


# --------------------------------------------------------------------------- #
# Summary, description, charts
# --------------------------------------------------------------------------- #

def samples_of(data: GeoData) -> list[TrackPoint]:
    if data.activity is not None and data.activity.samples:
        return data.activity.samples
    return [p for t in data.tracks if t.kind == "track" for p in t.points]


def _mean(values: list[float]) -> float | None:
    return sum(values) / len(values) if values else None


def summary(data: GeoData) -> dict:
    """The activity's facts: the device's session totals when present, else computed from the samples."""
    activity = data.activity or Activity()
    samples = samples_of(data)
    session = activity.session
    distances = [d for d in _distances(samples) if d is not None] if samples else []
    times = [s.time for s in samples if s.time]
    elapsed = (max(times) - min(times)).total_seconds() if len(times) > 1 else None
    positioned = Track(segments=[[s for s in samples if s.lat is not None and s.lon is not None]])
    stats = measure.track_stats(positioned)
    moving = stats.moving_s or None
    gain, loss = measure.climbs(s.ele for s in samples) if any(s.ele is not None for s in samples) else (None, None)
    hrs = [s.heart_rate for s in samples if s.heart_rate is not None]
    powers = [s.power for s in samples if s.power is not None]
    cadences = [s.cadence for s in samples if s.cadence is not None]
    speeds = [s.speed for s in samples if s.speed is not None]
    facts = {
        "sport": activity.sport, "sub_sport": activity.sub_sport, "start": activity.start or (min(times) if times else None),
        "device": activity.device,
        "distance_m": distances[-1] - distances[0] if len(distances) > 1 else None,
        "elapsed_s": elapsed, "timer_s": moving, "ascent_m": gain, "descent_m": loss,
        "avg_heart_rate": _mean(hrs), "max_heart_rate": max(hrs) if hrs else None,
        "avg_power": _mean(powers), "max_power": max(powers) if powers else None,
        "avg_cadence": _mean(cadences), "max_speed": max(speeds) if speeds else stats.max_speed,
        "calories": None, "laps": len(activity.laps), "samples": len(samples), "source": "the samples",
    }
    if session is not None:
        for key, value in (("distance_m", session.distance_m), ("elapsed_s", session.elapsed_s),
                           ("timer_s", session.timer_s), ("ascent_m", session.ascent_m),
                           ("descent_m", session.descent_m), ("avg_heart_rate", session.avg_heart_rate),
                           ("max_heart_rate", session.max_heart_rate), ("avg_power", session.avg_power),
                           ("max_power", session.max_power), ("avg_cadence", session.avg_cadence),
                           ("max_speed", session.max_speed), ("calories", session.calories)):
            if value is not None:
                facts[key] = value
        facts["source"] = "the device's session"
    elif activity.laps:
        lap_distance = [lap.distance_m for lap in activity.laps if lap.distance_m is not None]
        lap_timer = [lap.timer_s for lap in activity.laps if lap.timer_s is not None]
        if len(lap_distance) == len(activity.laps):
            facts["distance_m"] = sum(lap_distance)
        if len(lap_timer) == len(activity.laps):
            facts["timer_s"] = sum(lap_timer)
        calories = [lap.calories for lap in activity.laps if lap.calories]
        facts["calories"] = sum(calories) if calories else None
        facts["source"] = "the laps and the samples"
    time = facts["timer_s"] or facts["elapsed_s"]
    facts["avg_speed"] = (session.avg_speed if session is not None and session.avg_speed is not None else
                          facts["distance_m"] / time if facts["distance_m"] and time else None)
    return facts


def uses_pace(sport: str) -> bool:
    return any(word in (sport or "").lower() for word in PACE_SPORTS)


def _speed_text(speed: float | None, sport: str) -> str:
    if not speed:
        return "-"
    kmh = f"{speed * 3.6:.1f} km/h"
    return f"{measure.fmt_pace(speed)} ({kmh})" if uses_pace(sport) else kmh


def describe_activity(data: GeoData) -> str:
    facts = summary(data)
    activity = data.activity or Activity()
    sport = " ".join(v for v in (facts["sport"] or "activity", f"({facts['sub_sport']})" if facts["sub_sport"]
                                  and facts["sub_sport"] != "generic" else "") if v)
    lines = [f"Activity: {sport}" + (f", started {measure.iso(facts['start'])}" if facts["start"] else "")
             + (f", device {facts['device']}" if facts["device"] else "") + f" ({facts['samples']} samples)."]
    time_text = measure.fmt_duration(facts["timer_s"] or facts["elapsed_s"])
    if facts["timer_s"] and facts["elapsed_s"] and abs(facts["elapsed_s"] - facts["timer_s"]) >= 1:
        time_text += f" (elapsed {measure.fmt_duration(facts['elapsed_s'])})"
    speed_label = "average pace" if uses_pace(facts["sport"]) else "average speed"
    lines.append(f"Distance {measure.fmt_distance(facts['distance_m'])}, time {time_text}, {speed_label} "
                 f"{_speed_text(facts['avg_speed'], facts['sport'])}, max speed "
                 f"{facts['max_speed'] * 3.6:.1f} km/h." if facts["max_speed"] else
                 f"Distance {measure.fmt_distance(facts['distance_m'])}, time {time_text}, {speed_label} "
                 f"{_speed_text(facts['avg_speed'], facts['sport'])}.")
    extra = []
    if facts["avg_heart_rate"] is not None:
        extra.append(f"heart rate average {facts['avg_heart_rate']:.0f} bpm"
                     + (f", max {facts['max_heart_rate']:.0f} bpm" if facts["max_heart_rate"] is not None else ""))
    if facts["avg_power"] is not None:
        extra.append(f"power average {facts['avg_power']:.0f} W"
                     + (f", max {facts['max_power']:.0f} W" if facts["max_power"] is not None else ""))
    if facts["avg_cadence"] is not None:
        extra.append(f"cadence average {facts['avg_cadence']:.0f}")
    if facts["ascent_m"] is not None:
        extra.append(f"climb {facts['ascent_m']:.0f} m up, {facts['descent_m'] or 0:.0f} m down")
    if facts["calories"]:
        extra.append(f"{facts['calories']:.0f} kcal")
    if extra:
        text = "; ".join(extra)
        lines.append(text[0].upper() + text[1:] + ".")
    lines.append(f"(Totals from {facts['source']}.)")
    if activity.laps:
        lines.append(f"Laps ({len(activity.laps)}):")
        for index, lap in enumerate(activity.laps[:100], start=1):
            time = lap.timer_s if lap.timer_s is not None else lap.elapsed_s
            speed = lap.avg_speed or (lap.distance_m / time if lap.distance_m and time else None)
            parts = [f"  {index}. {measure.fmt_distance(lap.distance_m)} in {measure.fmt_duration(time)}",
                     _speed_text(speed, facts["sport"])]
            if lap.avg_heart_rate is not None:
                parts.append(f"HR {lap.avg_heart_rate:.0f}" + (f"/{lap.max_heart_rate:.0f}" if lap.max_heart_rate else "") + " bpm")
            if lap.avg_power is not None:
                parts.append(f"{lap.avg_power:.0f} W")
            if lap.ascent_m:
                parts.append(f"+{lap.ascent_m:.0f} m")
            if lap.intensity and lap.intensity != "active":
                parts.append(lap.intensity)
            if lap.trigger:
                parts.append(f"trigger {lap.trigger}")
            lines.append(", ".join(parts))
        if len(activity.laps) > 100:
            lines.append(f"  ... and {len(activity.laps) - 100} more laps")
    if activity.notes:
        lines.append("Activity notes: " + "; ".join(activity.notes))
    return "\n".join(lines)


def has_series(data: GeoData) -> bool:
    """True when the samples carry something to chart (elevation, heart rate, power, cadence, or times to get speed)."""
    samples = samples_of(data)
    return len(samples) >= 2 and any(s.ele is not None or s.heart_rate is not None or s.power is not None
                                     or s.cadence is not None for s in samples)


def activity_charts(data: GeoData, target: Path, width: int = 1000) -> Path:
    from engine.formats.geodata.render import line_charts

    samples = samples_of(data)
    if len(samples) < 2:
        raise ValueError("not enough samples for charts")
    step = max(1, len(samples) // MAX_CHART_POINTS)
    distances = _distances(samples)
    use_distance = sum(d is not None for d in distances) >= len(samples) * 0.8
    times = [s.time for s in samples]
    start: datetime | None = next((t for t in times if t), None)
    xs, picked = [], []
    for index in range(0, len(samples), step):
        if use_distance and distances[index] is not None:
            xs.append(distances[index] / 1000)
        elif not use_distance and times[index] and start:
            xs.append((times[index] - start).total_seconds() / 60)
        else:
            continue
        picked.append(index)
    if len(picked) < 2:
        raise ValueError("not enough positioned or timed samples for charts")
    sport = (data.activity.sport if data.activity else "") or ""
    speeds = []
    for index in picked:
        s = samples[index]
        speed = s.speed
        if speed is None and index > 0 and times[index] and times[index - 1] and distances[index] is not None \
                and distances[index - 1] is not None:
            dt = (times[index] - times[index - 1]).total_seconds()
            speed = (distances[index] - distances[index - 1]) / dt if dt > 0 else None
        speeds.append(speed)
    if uses_pace(sport):
        speed_panel = ("pace (min/km)", xs, [1000 / v / 60 if v and v > 0.5 else None for v in speeds])
    else:
        speed_panel = ("speed (km/h)", xs, [v * 3.6 if v is not None else None for v in speeds])
    panels = [("elevation (m)", xs, [samples[i].ele for i in picked]),
              ("heart rate (bpm)", xs, [samples[i].heart_rate for i in picked]),
              speed_panel,
              ("power (W)", xs, [samples[i].power for i in picked]),
              ("cadence", xs, [samples[i].cadence for i in picked])]
    title = (data.name or sport or "activity") + (f" - {sport}" if sport and sport != data.name else "")
    return line_charts(panels, "distance (km)" if use_distance else "time (min)", target, width, title)
