"""
The local Garmin store: one SQLite file (data/garmin/health.sqlite3 by default, garmin.store_path), owner only.

Tables
  samples          (metric, ts, value, source)       intraday values: heart_rate, stress, spo2, respiration, hrv,
                                                     body_battery, sleep_stage (SLEEP_STAGES code); ts = Unix seconds
  daily            (day, metric, value, source, derived)  one value per local day: steps, resting_hr, sleep_*_min,
                                                     sleep_score, hrv_last_night, hrv_weekly, hrv_status (code),
                                                     stress_avg, body_battery_max / min, spo2_avg, respiration_avg,
                                                     weight, body_fat, vo2max, calories, active_calories,
                                                     intensity_minutes, training_readiness...
  activities       one row per activity (start, sport, duration, distance, heart rate, climb, training effect, the
                   heart-rate histogram in seconds per bpm, best efforts, the stored FIT copy)
  strength_sets    the sets of a strength activity (exercise, reps, weight, duration)
  imported_files   SHA-256 of every file imported (a file is never imported twice)
  meta             the user profile read from the watch (age, gender, resting / max heart rate), JSON values

A value given by a source (the watch's own summary, Garmin Connect, Gadgetbridge) always wins over a value CarlEgid
derived from samples (derived = 1): a derived value never replaces a measured one. "max" puts keep the larger value
(the cumulative step count of a day grows during the day, file after file).
"""

from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
from datetime import date, datetime, timezone, tzinfo
from pathlib import Path
from typing import Any, Iterable

SLEEP_STAGES = {"awake": 1, "light": 2, "deep": 3, "rem": 4}
SLEEP_STAGE_NAMES = {code: name for name, code in SLEEP_STAGES.items()}
HRV_STATUS_CODES = {"none": 0, "poor": 1, "low": 2, "unbalanced": 3, "balanced": 4}
HRV_STATUS_NAMES = {code: name for name, code in HRV_STATUS_CODES.items()}

# Units of the daily metrics (what the tools print next to the numbers)
DAILY_UNITS = {
    "steps": "steps", "resting_hr": "bpm", "sleep_total_min": "min", "sleep_deep_min": "min", "sleep_light_min": "min",
    "sleep_rem_min": "min", "sleep_awake_min": "min", "sleep_score": "/100", "hrv_last_night": "ms", "hrv_weekly": "ms",
    "hrv_status": "", "stress_avg": "/100", "body_battery_max": "/100", "body_battery_min": "/100", "spo2_avg": "%",
    "respiration_avg": "breaths/min", "weight": "kg", "body_fat": "%", "vo2max": "ml/kg/min", "calories": "kcal",
    "active_calories": "kcal", "intensity_minutes": "min", "training_readiness": "/100", "distance": "m",
    "max_hr": "bpm", "floors": "floors",
}

SCHEMA = """
CREATE TABLE IF NOT EXISTS samples (metric TEXT NOT NULL, ts INTEGER NOT NULL, value REAL NOT NULL,
                                    source TEXT NOT NULL DEFAULT '', PRIMARY KEY (metric, ts));
CREATE TABLE IF NOT EXISTS daily (day TEXT NOT NULL, metric TEXT NOT NULL, value REAL NOT NULL,
                                  source TEXT NOT NULL DEFAULT '', derived INTEGER NOT NULL DEFAULT 0,
                                  PRIMARY KEY (day, metric));
CREATE TABLE IF NOT EXISTS activities (id TEXT PRIMARY KEY, start INTEGER NOT NULL, sport TEXT, sub_sport TEXT,
                                       name TEXT, duration_s REAL, distance_m REAL, avg_hr REAL, max_hr REAL,
                                       calories REAL, ascent_m REAL, training_effect REAL, anaerobic_effect REAL,
                                       training_load REAL, hr_seconds TEXT, best_efforts TEXT, file TEXT,
                                       source TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS strength_sets (activity_id TEXT NOT NULL, idx INTEGER NOT NULL, start INTEGER,
                                          exercise TEXT, reps INTEGER, weight_kg REAL, duration_s REAL,
                                          PRIMARY KEY (activity_id, idx));
CREATE TABLE IF NOT EXISTS imported_files (sha256 TEXT PRIMARY KEY, path TEXT, kind TEXT, imported_at REAL);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
CREATE INDEX IF NOT EXISTS activities_start ON activities (start);
"""

ACTIVITY_COLUMNS = ("id", "start", "sport", "sub_sport", "name", "duration_s", "distance_m", "avg_hr", "max_hr",
                    "calories", "ascent_m", "training_effect", "anaerobic_effect", "training_load", "hr_seconds",
                    "best_efforts", "file", "source")


def local_zone(name: str = "") -> tzinfo:
    """The time zone of the local days: garmin.timezone (an IANA name) or this computer's."""
    if name:
        try:
            from zoneinfo import ZoneInfo
            return ZoneInfo(name)
        except Exception:
            pass
    return _system_zone()


def _system_zone() -> tzinfo:
    """The system's named zone (its DST rules): a fixed offset taken once put a summer 00:30 on the day before."""
    try:
        from zoneinfo import ZoneInfo

        link = os.path.realpath("/etc/localtime")
        if "zoneinfo/" in link:
            return ZoneInfo(link.split("zoneinfo/", 1)[1])
        if os.environ.get("TZ"):
            return ZoneInfo(os.environ["TZ"].lstrip(":"))
    except Exception:
        pass
    return datetime.now().astimezone().tzinfo or timezone.utc


def to_ts(moment: datetime) -> int:
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return int(moment.timestamp())


def day_of(ts: float, zone: tzinfo) -> str:
    return datetime.fromtimestamp(ts, zone).date().isoformat()


class GarminStore:
    """Thread-safe access to the local store (one connection per call: SQLite is cheap to open)."""

    def __init__(self, path: Path, zone: tzinfo | None = None):
        self.path = Path(path)
        self.zone = zone or local_zone()
        self._lock = threading.Lock()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.executescript(SCHEMA)

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=30)
        conn.row_factory = sqlite3.Row
        return conn

    # ------------------------------------------------------------------ writes
    def put_samples(self, metric: str, rows: Iterable[tuple[int, float]], source: str) -> int:
        data = [(metric, int(ts), float(value), source) for ts, value in rows if value is not None]
        if not data:
            return 0
        with self._lock, self._connect() as conn:
            conn.executemany("INSERT OR REPLACE INTO samples (metric, ts, value, source) VALUES (?, ?, ?, ?)", data)
        return len(data)

    def put_daily(self, day: str, metric: str, value: float | None, source: str, derived: bool = False,
                  mode: str = "replace") -> bool:
        """One daily value; False when it was not stored (a derived value never replaces a measured one)."""
        if value is None:
            return False
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT value, derived FROM daily WHERE day = ? AND metric = ?", (day, metric)).fetchone()
            if row is not None:
                if derived and not row["derived"]:
                    return False
                if mode == "max" and row["value"] >= float(value) and (derived or not row["derived"]):
                    return False
            conn.execute("INSERT OR REPLACE INTO daily (day, metric, value, source, derived) VALUES (?, ?, ?, ?, ?)",
                         (day, metric, float(value), source, int(derived)))
        return True

    def put_activity(self, activity: dict, sets: list[dict] | None = None, prefer_existing: bool = False) -> None:
        """
        Stores an activity (id "act:<start Unix seconds>" for every source, so the same workout from the watch and
        from Garmin Connect is one row). The values already stored fill what the new row lacks; prefer_existing
        keeps every stored value (a Connect summary only adds what the watch's file did not have).
        """
        existing = self.activity(str(activity.get("id")))
        row = {key: activity.get(key) for key in ACTIVITY_COLUMNS}
        if existing:
            for key in ACTIVITY_COLUMNS:
                old = existing.get(key)
                if old in (None, "", {}):
                    continue
                if prefer_existing or row[key] in (None, "", {}):
                    row[key] = old
        for key in ("hr_seconds", "best_efforts"):
            if row[key] is not None and not isinstance(row[key], str):
                row[key] = json.dumps(row[key], sort_keys=True)
        row["source"] = row["source"] or ""
        with self._lock, self._connect() as conn:
            conn.execute(f"INSERT OR REPLACE INTO activities ({', '.join(ACTIVITY_COLUMNS)}) VALUES "
                         f"({', '.join('?' for _ in ACTIVITY_COLUMNS)})", [row[key] for key in ACTIVITY_COLUMNS])
            if sets:
                conn.execute("DELETE FROM strength_sets WHERE activity_id = ?", (row["id"],))
                conn.executemany(
                    "INSERT INTO strength_sets (activity_id, idx, start, exercise, reps, weight_kg, duration_s) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?)",
                    [(row["id"], index, s.get("start"), s.get("exercise"), s.get("reps"), s.get("weight_kg"),
                      s.get("duration_s")) for index, s in enumerate(sets)])

    def was_imported(self, sha256: str) -> bool:
        with self._connect() as conn:
            return conn.execute("SELECT 1 FROM imported_files WHERE sha256 = ?", (sha256,)).fetchone() is not None

    def mark_imported(self, sha256: str, path: str, kind: str) -> None:
        with self._lock, self._connect() as conn:
            conn.execute("INSERT OR REPLACE INTO imported_files (sha256, path, kind, imported_at) VALUES (?, ?, ?, ?)",
                         (sha256, path, kind, time.time()))

    def put_meta(self, key: str, value: Any) -> None:
        with self._lock, self._connect() as conn:
            conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)", (key, json.dumps(value)))

    def get_meta(self, key: str, default: Any = None) -> Any:
        with self._connect() as conn:
            row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        try:
            return json.loads(row["value"]) if row else default
        except ValueError:
            return default

    # ------------------------------------------------------------------ reads
    def samples(self, metric: str, start_ts: int | None = None, end_ts: int | None = None) -> list[tuple[int, float]]:
        query, args = "SELECT ts, value FROM samples WHERE metric = ?", [metric]
        if start_ts is not None:
            query, args = query + " AND ts >= ?", args + [int(start_ts)]
        if end_ts is not None:
            query, args = query + " AND ts < ?", args + [int(end_ts)]
        with self._connect() as conn:
            return [(r["ts"], r["value"]) for r in conn.execute(query + " ORDER BY ts", args)]

    def daily(self, metric: str, start: str | None = None, end: str | None = None) -> dict[str, float]:
        """{day: value} for start <= day <= end (ISO dates)."""
        query, args = "SELECT day, value FROM daily WHERE metric = ?", [metric]
        if start:
            query, args = query + " AND day >= ?", args + [start]
        if end:
            query, args = query + " AND day <= ?", args + [end]
        with self._connect() as conn:
            return {r["day"]: r["value"] for r in conn.execute(query + " ORDER BY day", args)}

    def daily_sources(self, day: str) -> dict[str, tuple[float, str, bool]]:
        with self._connect() as conn:
            return {r["metric"]: (r["value"], r["source"], bool(r["derived"]))
                    for r in conn.execute("SELECT * FROM daily WHERE day = ?", (day,))}

    def metrics(self) -> list[str]:
        with self._connect() as conn:
            return [r["metric"] for r in conn.execute("SELECT DISTINCT metric FROM daily ORDER BY metric")]

    def activities(self, start_ts: int | None = None, end_ts: int | None = None, sport: str = "") -> list[dict]:
        query, args = "SELECT * FROM activities WHERE 1 = 1", []
        if start_ts is not None:
            query, args = query + " AND start >= ?", args + [int(start_ts)]
        if end_ts is not None:
            query, args = query + " AND start < ?", args + [int(end_ts)]
        if sport:
            query, args = query + " AND sport = ?", args + [sport]
        with self._connect() as conn:
            rows = [dict(r) for r in conn.execute(query + " ORDER BY start", args)]
        for row in rows:
            for key in ("hr_seconds", "best_efforts"):
                try:
                    row[key] = json.loads(row[key]) if row[key] else {}
                except ValueError:
                    row[key] = {}
        return rows

    def activity(self, activity_id: str) -> dict | None:
        with self._connect() as conn:
            row = conn.execute("SELECT start FROM activities WHERE id = ?", (activity_id,)).fetchone()
        if row is None:
            return None
        return next((a for a in self.activities(row["start"], row["start"] + 1) if a["id"] == activity_id), None)

    def strength_sets(self, activity_ids: list[str] | None = None) -> list[dict]:
        query, args = "SELECT * FROM strength_sets", []
        if activity_ids is not None:
            if not activity_ids:
                return []
            query += f" WHERE activity_id IN ({', '.join('?' for _ in activity_ids)})"
            args = list(activity_ids)
        with self._connect() as conn:
            return [dict(r) for r in conn.execute(query + " ORDER BY activity_id, idx", args)]

    def counts(self) -> dict[str, Any]:
        """How much is stored (the dashboard says it before any number)."""
        with self._connect() as conn:
            first_day = conn.execute("SELECT MIN(day), MAX(day), COUNT(DISTINCT day) FROM daily").fetchone()
            activity = conn.execute("SELECT COUNT(*), MIN(start), MAX(start) FROM activities").fetchone()
            samples = conn.execute("SELECT COUNT(*) FROM samples").fetchone()[0]
            sources = [r[0] for r in conn.execute(
                "SELECT DISTINCT source FROM daily UNION SELECT DISTINCT source FROM activities") if r[0]]
        return {"first_day": first_day[0], "last_day": first_day[1], "days": first_day[2], "activities": activity[0],
                "samples": samples, "sources": sorted(set(sources))}


def parse_day(text: str) -> date:
    return date.fromisoformat(str(text).strip()[:10])
