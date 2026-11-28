"""
Public-transport timetables from a GTFS feed (.zip with stops.txt, routes.txt, trips.txt, stop_times.txt,
calendar.txt and / or calendar_dates.txt), offline, pure Python.

  load(path, day)       reads the feed for ONE service day: the trips running that day (calendar.txt weekdays and
                        date range, calendar_dates.txt additions / removals), plus the trips of the day before that
                        run past midnight (times beyond 24:00:00, shifted back a day). stop_times.txt is streamed and
                        only the rows of those trips are kept, so large regional feeds fit in memory.
  find_stops(query)     stops whose name holds every word of the query (accents and case ignored).
  departures(...)       the next departures from a stop (its station's platforms included) after a time.
  journeys(...)         the earliest arrivals from one place to another with transfers: the Connection Scan
                        Algorithm (Dibbelt et al. 2013) over the day's connections; a change of vehicle needs
                        `min_transfer_s` at the same station (stops sharing parent_station count as one station); up
                        to `count` alternatives, each departing after the previous one.
Times are the feed's local time (agency_timezone, reported). Nothing is estimated: every time comes from the feed.
"""

from __future__ import annotations

import csv
import io
import unicodedata
import zipfile
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from engine.formats.common.budget import check_size

MAX_FEED_BYTES = 1024 * 1024 * 1024
MAX_KEPT_STOP_TIMES = 4_000_000
DAY_S = 86400
WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
ROUTE_TYPES = {0: "tram", 1: "metro", 2: "train", 3: "bus", 4: "ferry", 5: "cable tram", 6: "aerial lift",
               7: "funicular", 11: "trolleybus", 12: "monorail"}


class FeedError(ValueError):
    """Not a GTFS feed, or a file of the feed that cannot be read."""


@dataclass
class Connection:
    departure: int                       # seconds after midnight of the service day
    arrival: int
    from_stop: str
    to_stop: str
    trip: str


@dataclass
class Feed:
    day: date
    timezone: str = ""
    agencies: list[str] = field(default_factory=list)
    stops: dict[str, dict] = field(default_factory=dict)            # stop_id -> {name, lat, lon, station}
    routes: dict[str, dict] = field(default_factory=dict)           # route_id -> {name, type, long_name}
    trips: dict[str, dict] = field(default_factory=dict)            # trip_id -> {route, headsign, shift}
    stop_times: dict[str, list[tuple[int, int, int, str]]] = field(default_factory=dict)  # trip -> (seq, arr, dep, stop)
    notes: list[str] = field(default_factory=list)

    def station(self, stop_id: str) -> str:
        return self.stops.get(stop_id, {}).get("station") or stop_id

    def stop_name(self, stop_id: str) -> str:
        return self.stops.get(stop_id, {}).get("name") or stop_id

    def route_label(self, trip_id: str) -> str:
        trip = self.trips.get(trip_id, {})
        route = self.routes.get(trip.get("route", ""), {})
        kind = ROUTE_TYPES.get(route.get("type"), "")
        name = route.get("name") or route.get("long_name") or trip.get("route", "")
        headsign = trip.get("headsign") or ""
        return " ".join(part for part in (kind, name, f"→ {headsign}" if headsign else "") if part)


def _plain(text: str) -> str:
    folded = unicodedata.normalize("NFKD", str(text or "")).encode("ascii", "ignore").decode().lower()
    return " ".join("".join(c if c.isalnum() else " " for c in folded).split())


def _seconds(value: str) -> int | None:
    parts = str(value or "").strip().split(":")
    if len(parts) != 3:
        return None
    try:
        hours, minutes, seconds = (int(p) for p in parts)
    except ValueError:
        return None
    return hours * 3600 + minutes * 60 + seconds


def clock(seconds: int) -> str:
    """HH:MM, "+1" when past midnight of the service day."""
    days, rest = divmod(int(seconds), DAY_S)
    text = f"{rest // 3600:02d}:{rest % 3600 // 60:02d}"
    return text + (f" (+{days})" if days else "")


def _rows(archive: zipfile.ZipFile, name: str):
    member = next((n for n in archive.namelist() if n.rsplit("/", 1)[-1] == name), None)
    if member is None:
        return None
    stream = io.TextIOWrapper(archive.open(member), encoding="utf-8-sig", errors="replace", newline="")
    return csv.DictReader(stream)


def _active_services(archive: zipfile.ZipFile, day: date) -> set[str]:
    services: set[str] = set()
    calendar = _rows(archive, "calendar.txt")
    stamp = day.strftime("%Y%m%d")
    if calendar is not None:
        weekday = WEEKDAYS[day.weekday()]
        for row in calendar:
            if row.get(weekday, "0").strip() == "1" and row.get("start_date", "") <= stamp <= row.get("end_date", ""):
                services.add(row["service_id"])
    dates = _rows(archive, "calendar_dates.txt")
    if dates is not None:
        for row in dates:
            if row.get("date", "").strip() != stamp:
                continue
            if row.get("exception_type", "").strip() == "1":
                services.add(row["service_id"])
            elif row.get("exception_type", "").strip() == "2":
                services.discard(row["service_id"])
    if calendar is None and dates is None:
        raise FeedError("the feed has neither calendar.txt nor calendar_dates.txt")
    return services


def load(path: Path, day: date) -> Feed:
    """The feed's timetable of one service day (see the module docstring)."""
    path = Path(path)
    check_size(path, MAX_FEED_BYTES, FeedError, "{name} is larger than {mb} MB")
    try:
        archive = zipfile.ZipFile(path)
    except zipfile.BadZipFile as exc:
        raise FeedError(f"{path.name} is not a GTFS .zip") from exc
    feed = Feed(day)
    with archive:
        for required in ("stops.txt", "trips.txt", "stop_times.txt"):
            if _rows(archive, required) is None:
                raise FeedError(f"not a GTFS feed: {required} is missing")
        agencies = _rows(archive, "agency.txt")
        for row in agencies or []:
            feed.agencies.append(row.get("agency_name", ""))
            feed.timezone = feed.timezone or row.get("agency_timezone", "")
        for row in _rows(archive, "stops.txt"):
            try:
                lat, lon = float(row.get("stop_lat") or "nan"), float(row.get("stop_lon") or "nan")
            except ValueError:
                lat = lon = float("nan")
            feed.stops[row["stop_id"]] = {"name": row.get("stop_name", ""), "lat": lat, "lon": lon,
                                          "station": row.get("parent_station", "") or "",
                                          "type": row.get("location_type", "") or "0"}
        for row in _rows(archive, "routes.txt") or []:
            try:
                kind = int(row.get("route_type") or -1)
            except ValueError:
                kind = -1
            feed.routes[row["route_id"]] = {"name": row.get("route_short_name", ""), "type": kind,
                                            "long_name": row.get("route_long_name", "")}
        today = _active_services(archive, day)
        yesterday = _active_services(archive, day - timedelta(days=1))
        for row in _rows(archive, "trips.txt"):
            service = row.get("service_id", "")
            info = {"route": row.get("route_id", ""), "headsign": row.get("trip_headsign", "")}
            if service in today:
                feed.trips[row["trip_id"]] = {**info, "shift": 0}
            if service in yesterday:                          # its after-midnight part runs on this day
                feed.trips[row["trip_id"] + "@prev"] = {**info, "shift": -DAY_S}
        kept = 0
        for row in _rows(archive, "stop_times.txt"):
            trip_id = row.get("trip_id", "")
            for key in (trip_id, trip_id + "@prev"):
                trip = feed.trips.get(key)
                if trip is None:
                    continue
                arrival = _seconds(row.get("arrival_time", ""))
                departure = _seconds(row.get("departure_time", ""))
                if arrival is None and departure is None:
                    continue                                  # an untimed stop (interpolation is not guessed)
                arrival = departure if arrival is None else arrival
                departure = arrival if departure is None else departure
                arrival += trip["shift"]
                departure += trip["shift"]
                if trip["shift"] and departure < 0:
                    continue                                  # yesterday's part before midnight: not this day
                try:
                    sequence = int(row.get("stop_sequence") or 0)
                except ValueError:
                    sequence = 0
                feed.stop_times.setdefault(key, []).append((sequence, arrival, departure, row.get("stop_id", "")))
                kept += 1
            if kept > MAX_KEPT_STOP_TIMES:
                feed.notes.append(f"the day holds more than {MAX_KEPT_STOP_TIMES:,} stop times: the rest was "
                                  "not read (results may miss late trips)")
                break
    for times in feed.stop_times.values():
        times.sort()
    return feed


def find_stops(feed: Feed, query: str, limit: int = 15) -> list[tuple[str, dict]]:
    words = _plain(query).split()
    if not words:
        return []
    found = [(stop_id, stop) for stop_id, stop in feed.stops.items()
             if all(word in _plain(stop["name"]).split() or word in _plain(stop["name"]) for word in words)]
    exact = _plain(query)
    found.sort(key=lambda item: (_plain(item[1]["name"]) != exact, len(item[1]["name"]), item[1]["name"]))
    return found[:limit]


def _stations_of(feed: Feed, query: str) -> set[str]:
    """The station keys of every stop matching the query (a stop id is accepted as is)."""
    if query in feed.stops:
        return {feed.station(query)}
    return {feed.station(stop_id) for stop_id, _ in find_stops(feed, query, limit=50)}


def departures(feed: Feed, stop_query: str, after_s: int, limit: int = 15) -> list[dict]:
    stations = _stations_of(feed, stop_query)
    rows = []
    for trip_id, times in feed.stop_times.items():
        for index, (_, _, departure, stop_id) in enumerate(times):
            if feed.station(stop_id) in stations and departure >= after_s and index < len(times) - 1:
                rows.append({"time": departure, "clock": clock(departure), "stop": feed.stop_name(stop_id),
                             "line": feed.route_label(trip_id), "trip": trip_id.removesuffix("@prev"),
                             "last_stop": feed.stop_name(times[-1][3])})
    rows.sort(key=lambda row: row["time"])
    return rows[:limit]


def connections(feed: Feed) -> list[Connection]:
    result = []
    for trip_id, times in feed.stop_times.items():
        for current, following in zip(times, times[1:]):
            result.append(Connection(current[2], following[1], current[3], following[3], trip_id))
    result.sort(key=lambda c: (c.departure, c.arrival))
    return result


def _scan(feed: Feed, conns: list[Connection], origins: set[str], targets: set[str], start_s: int,
          min_transfer_s: int) -> list[tuple[Connection, Connection]] | None:
    """One earliest-arrival journey (legs as (board, alight) connections) or None."""
    best: dict[str, int] = {station: start_s for station in origins}
    reached_by: dict[str, tuple[Connection, Connection]] = {}
    boarded: dict[str, Connection] = {}
    target_best = None
    for conn in conns:
        if conn.departure < start_s:
            continue
        if target_best is not None and conn.departure >= target_best:
            break
        here = feed.station(conn.from_stop)
        if conn.trip not in boarded:
            arrived = best.get(here)
            if arrived is None:
                continue
            slack = 0 if here in origins else min_transfer_s
            if arrived + slack > conn.departure:
                continue
            boarded[conn.trip] = conn
        there = feed.station(conn.to_stop)
        if conn.arrival < best.get(there, 1 << 40):
            best[there] = conn.arrival
            reached_by[there] = (boarded[conn.trip], conn)
            if there in targets and (target_best is None or conn.arrival < target_best):
                target_best = conn.arrival
    if target_best is None:
        return None
    end = min((s for s in targets if s in reached_by), key=lambda s: best[s])
    legs, station = [], end
    while station not in origins and len(legs) < 50:     # origins are never improved: the walk always ends there
        board, alight = reached_by[station]
        legs.insert(0, (board, alight))
        station = feed.station(board.from_stop)
    return legs


def journeys(feed: Feed, origin: str, destination: str, after_s: int, count: int = 3,
             min_transfer_s: int = 120) -> tuple[list[dict], dict]:
    """Up to `count` journeys and {origins, destinations} as found in the feed."""
    origins, targets = _stations_of(feed, origin), _stations_of(feed, destination)
    info = {"origins": sorted({feed.stop_name(s) for s in origins}),
            "destinations": sorted({feed.stop_name(s) for s in targets})}
    if not origins or not targets:
        return [], info
    conns = connections(feed)
    result, start = [], after_s
    for _ in range(max(1, min(int(count), 10))):
        legs = _scan(feed, conns, origins, targets, start, int(min_transfer_s))
        if not legs:
            break
        rows = [{"line": feed.route_label(board.trip), "from": feed.stop_name(board.from_stop),
                 "departure": clock(board.departure), "to": feed.stop_name(alight.to_stop),
                 "arrival": clock(alight.arrival), "trip": board.trip.removesuffix("@prev")} for board, alight in legs]
        depart, arrive = legs[0][0].departure, legs[-1][1].arrival
        result.append({"departure": clock(depart), "arrival": clock(arrive),
                       "duration_min": round((arrive - depart) / 60), "transfers": len(legs) - 1, "legs": rows})
        start = depart + 60
    return result, info
