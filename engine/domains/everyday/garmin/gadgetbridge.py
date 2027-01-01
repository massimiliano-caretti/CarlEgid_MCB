"""
Import of the Gadgetbridge database (the open-source Android companion app; its data stays on the user's devices).

The user exports it from Gadgetbridge (Settings > Data management > Export database: a SQLite file, often named
"Gadgetbridge" without an extension) and gives CarlEgid the file. It is opened READ-ONLY (SQLite URI mode=ro,
immutable: not even a journal is written next to it). Tables read when present (column names matched without case;
timestamps in seconds or milliseconds, told apart by their size):
  GARMIN_ACTIVITY_SAMPLE, MI_BAND_ACTIVITY_SAMPLE, ... any *_ACTIVITY_SAMPLE   heart rate (HEART_RATE), steps per
                                                                               sample (STEPS, summed per day)
  GARMIN_STRESS_SAMPLE (STRESS)            GARMIN_BODY_ENERGY_SAMPLE (ENERGY: Body Battery)
  GARMIN_SPO2_SAMPLE (SPO2)                GARMIN_RESPIRATORY_RATE_SAMPLE (RESPIRATORY_RATE)
  GARMIN_HRV_VALUE_SAMPLE (VALUE)          GARMIN_HRV_SUMMARY_SAMPLE (LAST_NIGHT_AVERAGE, WEEKLY_AVERAGE, STATUS_NUM)
  GARMIN_SLEEP_STAGE_SAMPLE (STAGE: 0 deep, 1 light, 2 rem, 3 awake: the Garmin codes Gadgetbridge stores)
  GARMIN_SLEEP_STATS_SAMPLE (SLEEP_SCORE)  BASE_ACTIVITY_SUMMARY (activities: START_TIME, END_TIME, NAME)
Invalid values (0 / 255 heart rates, negative stress) are skipped. Unknown tables are ignored.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

from engine.domains.everyday.garmin.health_fit import derive_days
from engine.domains.everyday.garmin.store import GarminStore, day_of

SOURCE = "gadgetbridge"
# Gadgetbridge's Garmin sleep stage codes -> CarlEgid's (store.SLEEP_STAGES)
GARMIN_STAGES = {0: 3, 1: 2, 2: 4, 3: 1}
HRV_STATUS_FROM_GB = {0: 0, 1: 1, 2: 2, 3: 3, 4: 4}
SIMPLE_SAMPLES = (("GARMIN_STRESS_SAMPLE", "STRESS", "stress", 0, 100),
                  ("GARMIN_BODY_ENERGY_SAMPLE", "ENERGY", "body_battery", 0, 100),
                  ("GARMIN_SPO2_SAMPLE", "SPO2", "spo2", 50, 100),
                  ("GARMIN_RESPIRATORY_RATE_SAMPLE", "RESPIRATORY_RATE", "respiration", 1, 80),
                  ("GARMIN_HRV_VALUE_SAMPLE", "VALUE", "hrv", 1, 300))
MAX_ROWS = 5_000_000


def _seconds(value) -> int | None:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    return number // 1000 if number > 100_000_000_000 else number


def _columns(conn: sqlite3.Connection, table: str) -> dict[str, str]:
    return {row[1].upper(): row[1] for row in conn.execute(f'PRAGMA table_info("{table}")')}


def open_readonly(path: Path) -> sqlite3.Connection:
    uri = Path(path).resolve().as_uri() + "?mode=ro&immutable=1"
    conn = sqlite3.connect(uri, uri=True, timeout=10)
    conn.execute("SELECT name FROM sqlite_master LIMIT 1")              # not a database: raises here
    return conn


def import_database(path: Path, store: GarminStore) -> dict:
    """Reads the database into the store; returns counts per table and the days touched."""
    conn = open_readonly(path)
    counts: dict[str, int] = {}
    days: set[str] = set()
    try:
        tables = {row[0].upper(): row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        steps: dict[str, float] = {}
        for upper, table in tables.items():
            if not upper.endswith("_ACTIVITY_SAMPLE"):
                continue
            cols = _columns(conn, table)
            if "TIMESTAMP" not in cols:
                continue
            wanted = [cols[c] for c in ("TIMESTAMP", "HEART_RATE", "STEPS") if c in cols]
            heart = []
            for row in conn.execute(f'SELECT {", ".join(wanted)} FROM "{table}" LIMIT {MAX_ROWS}'):
                record = dict(zip([c.upper() for c in wanted], row))
                ts = _seconds(record.get("TIMESTAMP"))
                if ts is None:
                    continue
                hr = record.get("HEART_RATE")
                if hr is not None and 25 <= hr <= 240:
                    heart.append((ts, hr))
                if record.get("STEPS") and record["STEPS"] > 0:
                    day = day_of(ts, store.zone)
                    steps[day] = steps.get(day, 0.0) + record["STEPS"]
            counts[table] = store.put_samples("heart_rate", heart, SOURCE)
            days.update(day_of(ts, store.zone) for ts, _ in heart)
        for day, total in steps.items():
            store.put_daily(day, "steps", total, SOURCE, mode="max")
            days.add(day)
        for table_name, column, metric, low, high in SIMPLE_SAMPLES:
            table = tables.get(table_name)
            if table is None:
                continue
            cols = _columns(conn, table)
            if "TIMESTAMP" not in cols or column not in cols:
                continue
            rows = []
            for ts, value in conn.execute(f'SELECT "{cols["TIMESTAMP"]}", "{cols[column]}" FROM "{table}" LIMIT {MAX_ROWS}'):
                ts = _seconds(ts)
                if ts is not None and value is not None and low <= value <= high:
                    rows.append((ts, value))
            counts[table] = store.put_samples(metric, rows, SOURCE)
            days.update(day_of(ts, store.zone) for ts, _ in rows)
        table = tables.get("GARMIN_SLEEP_STAGE_SAMPLE")
        if table is not None and {"TIMESTAMP", "STAGE"} <= set(_columns(conn, table)):
            cols = _columns(conn, table)
            rows = [(_seconds(ts), GARMIN_STAGES[stage]) for ts, stage in
                    conn.execute(f'SELECT "{cols["TIMESTAMP"]}", "{cols["STAGE"]}" FROM "{table}" LIMIT {MAX_ROWS}')
                    if stage in GARMIN_STAGES and _seconds(ts) is not None]
            counts[table] = store.put_samples("sleep_stage", rows, SOURCE)
            days.update(day_of(ts, store.zone) for ts, _ in rows)
        table = tables.get("GARMIN_HRV_SUMMARY_SAMPLE")
        if table is not None:
            cols = _columns(conn, table)
            picked = [c for c in ("TIMESTAMP", "LAST_NIGHT_AVERAGE", "WEEKLY_AVERAGE", "STATUS_NUM") if c in cols]
            if "TIMESTAMP" in picked:
                stored = 0
                for row in conn.execute(f'SELECT {", ".join(cols[c] for c in picked)} FROM "{table}"'):
                    record = dict(zip(picked, row))
                    day = day_of(_seconds(record["TIMESTAMP"]) or 0, store.zone)
                    for key, metric in (("LAST_NIGHT_AVERAGE", "hrv_last_night"), ("WEEKLY_AVERAGE", "hrv_weekly")):
                        if record.get(key):
                            stored += store.put_daily(day, metric, record[key], SOURCE)
                    if record.get("STATUS_NUM") in HRV_STATUS_FROM_GB:
                        stored += store.put_daily(day, "hrv_status", HRV_STATUS_FROM_GB[record["STATUS_NUM"]], SOURCE)
                    days.add(day)
                counts[table] = stored
        table = tables.get("GARMIN_SLEEP_STATS_SAMPLE")
        if table is not None and {"TIMESTAMP", "SLEEP_SCORE"} <= set(_columns(conn, table)):
            cols = _columns(conn, table)
            stored = 0
            for ts, score in conn.execute(f'SELECT "{cols["TIMESTAMP"]}", "{cols["SLEEP_SCORE"]}" FROM "{table}"'):
                if score and _seconds(ts) is not None:
                    day = day_of(_seconds(ts), store.zone)
                    stored += store.put_daily(day, "sleep_score", score, SOURCE)
                    days.add(day)
            counts[table] = stored
        table = tables.get("BASE_ACTIVITY_SUMMARY")
        if table is not None:
            cols = _columns(conn, table)
            if {"START_TIME", "END_TIME"} <= set(cols):
                stored = 0
                name = f'"{cols["NAME"]}"' if "NAME" in cols else "''"
                for start, end, title in conn.execute(
                        f'SELECT "{cols["START_TIME"]}", "{cols["END_TIME"]}", {name} FROM "{table}"'):
                    start, end = _seconds(start), _seconds(end)
                    if start is None:
                        continue
                    store.put_activity({"id": f"act:{start}", "start": start, "name": title or "",
                                        "duration_s": (end - start) if end else None, "source": SOURCE},
                                       prefer_existing=True)
                    stored += 1
                counts[table] = stored
    finally:
        conn.close()
    derive_days(store, days)
    return {"tables": counts, "days": sorted(days)}
