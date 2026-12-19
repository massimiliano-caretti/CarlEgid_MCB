"""
The watch's FIT files into the local store: activities (with strength sets) and the health files (monitoring, sleep,
HRV status, stress, SpO2, respiration, weight), read with CarlEgid's own FIT parser (engine/formats/geodata/fit.py).

What each message gives
  monitoring          heart rate (often with only a 16-bit time: rebuilt from the last full timestamp, as the FIT
                      SDK says) -> heart_rate samples; "cycles" are cumulative over the local day per activity type:
                      the steps of a day = the sum over walking / running / generic of the largest count seen
  sleep_level         the sleep stage from that moment on -> sleep_stage samples (awake / light / deep / rem)
  sleep_assessment    the sleep score -> daily sleep_score of the day the user woke up
  hrv_status_summary  last-night and 7-day averages and the status -> daily hrv_last_night / hrv_weekly / hrv_status
  hrv_value           5-minute RMSSD values -> hrv samples
  stress_level        0-100 (negative codes = off wrist / too much motion: skipped) -> stress samples
  spo2_data, respiration_rate, weight_scale, user_profile (age, gender, resting / max heart rate: the meta table)
  session / record    an activity: totals of the device's session, heart-rate histogram (seconds per bpm), the best
                      efforts of running sports, training effect; set messages -> strength sets

derive_days() then computes, for the days touched, what the files do not state (never replacing a stated value):
resting heart rate = the lowest 30-minute average of the day's heart rate (the definition Garmin documents), the
averages of stress / SpO2 / respiration, the sleep stages' minutes of the night that ENDS that day, Body Battery
high / low, and the nightly HRV average when no status summary exists.
"""

from __future__ import annotations

import hashlib
import math
import shutil
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

from engine.domains.everyday.garmin.store import HRV_STATUS_CODES, SLEEP_STAGES, GarminStore, day_of, to_ts

STEP_TYPES = {"walking", "running", "generic"}
RUNNING_SPORTS = {"running", "trail_running", "track", "treadmill"}
TRACK_SUFFIXES = (".gpx", ".kml", ".kmz")      # recorded tracks of other apps / devices: activities when timed
TRACK_SPORTS = {"run": "running", "running": "running", "trail running": "trail_running", "ride": "cycling",
                "cycling": "cycling", "biking": "cycling", "bike": "cycling", "walk": "walking", "walking": "walking",
                "hike": "hiking", "hiking": "hiking", "swim": "swimming", "swimming": "swimming"}
BEST_EFFORTS_M = (400, 1000, 1609.344, 5000, 10000, 21097.5, 42195)
MAX_SAMPLE_GAP_S = 30            # a longer gap between two samples (a pause) counts for at most this much
SLEEP_SPLIT_S = 3 * 3600         # sleep stages further apart start a new sleep
RESTING_WINDOW_S = 30 * 60
FIT_EPOCH_UNIX = 631065600       # 1989-12-31 00:00 UTC
ACTIVITY_MESSAGES = {"session", "record", "lap"}
HEALTH_MESSAGES = {"monitoring", "sleep_level", "sleep_assessment", "hrv_status_summary", "hrv_value", "stress_level",
                   "spo2_data", "respiration_rate", "weight_scale"}

EXERCISE_CATEGORIES = {
    0: "bench_press", 1: "calf_raise", 2: "cardio", 3: "carry", 4: "chop", 5: "core", 6: "crunch", 7: "curl",
    8: "deadlift", 9: "flye", 10: "hip_raise", 11: "hip_stability", 12: "hip_swing", 13: "hyperextension",
    14: "lateral_raise", 15: "leg_curl", 16: "leg_raise", 17: "lunge", 18: "olympic_lift", 19: "plank", 20: "plyo",
    21: "pull_up", 22: "push_up", 23: "row", 24: "shoulder_press", 25: "shoulder_stability", 26: "shrug",
    27: "sit_up", 28: "squat", 29: "total_body", 30: "triceps_extension", 31: "warm_up", 32: "run",
}


@dataclass
class ImportResult:
    file: str
    kind: str = ""                       # activity | monitoring | sleep | hrv | metrics | workout | other
    samples: int = 0
    daily: int = 0
    activity: str = ""                   # the stored activity id
    sets: int = 0
    days: set[str] = field(default_factory=set)
    skipped: str = ""                    # why nothing was imported ("already imported", "not a FIT file"...)
    notes: list[str] = field(default_factory=list)

    def line(self) -> str:
        if self.skipped:
            return f"{self.file}: skipped ({self.skipped})"
        parts = [self.kind]
        if self.activity:
            parts.append(f"activity {self.activity}" + (f" with {self.sets} strength sets" if self.sets else ""))
        if self.samples:
            parts.append(f"{self.samples} samples")
        if self.daily:
            parts.append(f"{self.daily} daily values")
        return f"{self.file}: " + ", ".join(parts) + (f" ({'; '.join(self.notes)})" if self.notes else "")


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _ts(value) -> int | None:
    return to_ts(value) if isinstance(value, datetime) else None


# --------------------------------------------------------------------------- #
# One file
# --------------------------------------------------------------------------- #

def import_file(path: Path, store: GarminStore, copy_to: Path | None = None, source: str = "watch") -> ImportResult:
    """
    Reads one .fit (or a .tcx activity, or a timed .gpx / .kml / .kmz track of another app) into the store. copy_to: a folder of CarlEgid's data where a copy is kept (the
    watch deletes its old files; the copy is what the activity's "file" points to). Never changes the source file.
    """
    from engine.formats.geodata.fit import FitError, parse_fit

    path = Path(path)
    result = ImportResult(path.name)
    try:
        digest = sha256_of(path)
    except OSError as exc:
        result.skipped = f"not readable: {exc}"
        return result
    if store.was_imported(digest):
        result.skipped = "already imported"
        return result
    kept = path
    if copy_to is not None:
        kept = _keep_copy(path, Path(copy_to), digest)
    suffix = path.suffix.lower()
    if suffix == ".tcx" or suffix in TRACK_SUFFIXES:
        try:
            _import_activity(kept, store, result, source, fit=None)
        except Exception as exc:                     # a damaged / foreign XML file: skipped, the others go on
            result.skipped = f"not a readable {suffix[1:].upper()} file: {type(exc).__name__}: {str(exc)[:200]}"
            return result
        if result.skipped:
            return result
        store.mark_imported(digest, str(kept), result.kind)
        return result
    try:
        fit = parse_fit(path.read_bytes())
    except (FitError, OSError) as exc:
        result.skipped = f"not a readable FIT file: {exc}"
        return result
    names = {m.name for m in fit.messages}
    file_id = next(iter(fit.of("file_id")), None)
    file_type = file_id.fields.get("type") if file_id else None
    if not fit.crc_ok:
        result.notes.append("CRC mismatch: values read as they are")
    _profile(fit, store)
    if names & {"session", "record"} and file_type in (None, 4):
        try:
            _import_activity(kept, store, result, source, fit=fit)
        except Exception as exc:                     # values the reader cannot use: the health data still come in
            result.notes.append(f"activity not read: {type(exc).__name__}: {str(exc)[:200]}")
    elif "workout_step" in names:
        result.kind = "workout"
    if names & HEALTH_MESSAGES:
        _import_health(fit, store, result, source)
    if not result.kind:
        result.kind = "other"
        result.notes.append("no activity or health data CarlEgid reads in this file")
    derive_days(store, result.days, source="derived")
    store.mark_imported(digest, str(kept), result.kind)
    return result


def _keep_copy(path: Path, folder: Path, digest: str) -> Path:
    """A copy in CarlEgid's data folder (never replacing a different file: the hash is part of the name if needed)."""
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / path.name
    if target.exists():
        try:
            if sha256_of(target) == digest:
                return target
        except OSError:
            pass
        target = folder / f"{path.stem}_{digest[:10]}{path.suffix}"
        if target.exists():
            return target
    shutil.copy2(path, target)
    return target


def _profile(fit, store: GarminStore) -> None:
    profile = next(iter(fit.of("user_profile")), None)
    if profile is None:
        return
    current = store.get_meta("profile", {}) or {}
    for key in ("gender", "age", "height", "weight", "resting_heart_rate", "default_max_heart_rate"):
        value = profile.fields.get(key)
        if value is not None:
            current[key] = {0: "female", 1: "male"}.get(value, value) if key == "gender" else value
    store.put_meta("profile", current)


# --------------------------------------------------------------------------- #
# Activities
# --------------------------------------------------------------------------- #

def _import_activity(path: Path, store: GarminStore, result: ImportResult, source: str, fit) -> None:
    from engine.formats.geodata.sport import read_fit_file, read_tcx, samples_of, summary

    suffix = path.suffix.lower()
    if suffix in TRACK_SUFFIXES:
        from engine.formats.geodata.files import read_geo

        data = read_geo(path)
        if not any(point.time for point in samples_of(data)):
            result.skipped = "no timed track (a route, a course or places): not an activity"
            return
    else:
        data = read_tcx(path.read_bytes()) if suffix == ".tcx" else read_fit_file(path)
    facts = summary(data)
    if not facts.get("sport") and suffix in TRACK_SUFFIXES:
        kind = next((str(t.properties.get("type") or "") for t in data.tracks if t.properties.get("type")), "")
        facts["sport"] = TRACK_SPORTS.get(kind.strip().lower().replace("_", " "), "")
    start = facts.get("start")
    if start is None:
        result.notes.append("activity without a start time: not stored")
        result.kind = "activity"
        return
    samples = data.activity.samples if data.activity else []
    session = next(iter(fit.of("session")), None).fields if fit is not None and fit.of("session") else {}
    activity_id = f"act:{to_ts(start)}"
    sport = facts.get("sport") or ""
    row = {"id": activity_id, "start": to_ts(start), "sport": sport, "sub_sport": facts.get("sub_sport") or "",
           "name": data.name or "", "duration_s": facts.get("timer_s") or facts.get("elapsed_s"),
           "distance_m": facts.get("distance_m"), "avg_hr": facts.get("avg_heart_rate"),
           "max_hr": facts.get("max_heart_rate"), "calories": facts.get("calories"), "ascent_m": facts.get("ascent_m"),
           "training_effect": session.get("total_training_effect"),
           "anaerobic_effect": session.get("total_anaerobic_training_effect"),
           "hr_seconds": hr_histogram(samples), "best_efforts": best_efforts(samples) if sport in RUNNING_SPORTS else {},
           "file": str(path), "source": source}
    sets = strength_sets(fit) if fit is not None else []
    store.put_activity(row, sets)
    result.kind, result.activity, result.sets = "activity", activity_id, len(sets)
    result.days.add(day_of(row["start"], store.zone))


def hr_histogram(samples) -> dict[str, float]:
    """Seconds spent at each heart rate (bpm, as text keys), gaps capped at MAX_SAMPLE_GAP_S."""
    timed = [(s.time, s.heart_rate) for s in samples if s.time is not None and s.heart_rate]
    seconds: dict[str, float] = {}
    for (time, hr), (after, _) in zip(timed, timed[1:]):
        gap = min(max((after - time).total_seconds(), 0.0), MAX_SAMPLE_GAP_S)
        if gap > 0:
            key = str(int(round(hr)))
            seconds[key] = seconds.get(key, 0.0) + gap
    return seconds


def best_efforts(samples) -> dict[str, float]:
    """Shortest time (s) to cover each distance of BEST_EFFORTS_M, from the device's cumulative distance."""
    points = [(s.time, s.distance) for s in samples if s.time is not None and s.distance is not None]
    if len(points) < 2:
        return {}
    times = [(t - points[0][0]).total_seconds() for t, _ in points]
    distances = [d for _, d in points]
    best: dict[str, float] = {}
    for target in BEST_EFFORTS_M:
        if distances[-1] - distances[0] < target:
            break
        shortest = math.inf
        left = 0
        for right in range(len(points)):
            while left < right and distances[right] - distances[left + 1] >= target:
                left += 1
            if distances[right] - distances[left] >= target:
                covered = distances[right] - distances[left]
                # linear interpolation inside the last segment: the time to cover exactly `target`
                span = times[right] - times[left]
                shortest = min(shortest, span * target / covered if covered else span)
        if shortest < math.inf:
            best[f"{target:g}"] = round(shortest, 1)
    return best


def strength_sets(fit) -> list[dict]:
    """The active sets of a strength activity (exercise category, reps, weight in kg, duration)."""
    sets = []
    for message in fit.of("set"):
        f = message.fields
        if f.get("set_type") not in (None, "active"):
            continue
        category = f.get("category")
        if isinstance(category, tuple):
            category = next((c for c in category if c is not None), None)
        name = EXERCISE_CATEGORIES.get(category, "unknown" if category in (None, 65534) else f"category_{category}")
        start = f.get("start_time") or f.get("timestamp")
        sets.append({"start": _ts(start), "exercise": name, "reps": f.get("repetitions"), "weight_kg": f.get("weight"),
                     "duration_s": f.get("duration")})
    return sets


# --------------------------------------------------------------------------- #
# Health files
# --------------------------------------------------------------------------- #

def _import_health(fit, store: GarminStore, result: ImportResult, source: str) -> None:
    zone = store.zone
    samples: dict[str, list[tuple[int, float]]] = {}
    steps: dict[tuple[str, str], float] = {}            # (day, activity type) -> largest cumulative count
    distance: dict[tuple[str, str], float] = {}
    sleep_times: list[int] = []
    daily: list[tuple[str, str, float]] = []
    last_full: int | None = None
    kinds = set()
    for message in fit.messages:
        f = message.fields
        stamp = _ts(f.get("timestamp"))
        if stamp is not None:
            last_full = stamp
        name = message.name
        if name == "monitoring":
            kinds.add("monitoring")
            moment = stamp
            if moment is None and f.get("timestamp_16") is not None and last_full is not None:
                # the 16 bits are those of the FIT time (seconds since 1989-12-31), not of the Unix time
                moment = last_full + ((int(f["timestamp_16"]) - ((last_full - FIT_EPOCH_UNIX) & 0xFFFF)) & 0xFFFF)
            if moment is None:
                continue
            if f.get("heart_rate"):
                samples.setdefault("heart_rate", []).append((moment, f["heart_rate"]))
            kind = str(f.get("activity_type") or "")
            day = day_of(moment, zone)
            if f.get("cycles") is not None and kind in STEP_TYPES:
                steps[(day, kind)] = max(steps.get((day, kind), 0.0), float(f["cycles"]))
            if f.get("distance") is not None and kind:
                distance[(day, kind)] = max(distance.get((day, kind), 0.0), float(f["distance"]))
        elif name == "sleep_level" and stamp is not None:
            kinds.add("sleep")
            code = SLEEP_STAGES.get(str(f.get("sleep_level") or ""))
            if code:
                samples.setdefault("sleep_stage", []).append((stamp, code))
                sleep_times.append(stamp)
        elif name == "sleep_assessment":
            kinds.add("sleep")
            if f.get("overall_sleep_score") is not None:
                daily.append(("@sleep", "sleep_score", f["overall_sleep_score"]))
        elif name == "hrv_status_summary" and stamp is not None:
            kinds.add("hrv")
            day = day_of(stamp, zone)
            for field_name, metric in (("last_night_average", "hrv_last_night"), ("weekly_average", "hrv_weekly")):
                if f.get(field_name) is not None:
                    daily.append((day, metric, f[field_name]))
            if f.get("hrv_status") in HRV_STATUS_CODES:
                daily.append((day, "hrv_status", HRV_STATUS_CODES[f["hrv_status"]]))
        elif name == "hrv_value" and stamp is not None and f.get("value"):
            kinds.add("hrv")
            samples.setdefault("hrv", []).append((stamp, f["value"]))
        elif name == "stress_level":
            moment = _ts(f.get("stress_level_time"))
            value = f.get("stress_level_value")
            if moment is not None and value is not None and 0 <= value <= 100:
                kinds.add("monitoring")
                samples.setdefault("stress", []).append((moment, value))
        elif name == "spo2_data" and stamp is not None and f.get("reading_spo2"):
            if 50 <= f["reading_spo2"] <= 100:
                samples.setdefault("spo2", []).append((stamp, f["reading_spo2"]))
        elif name == "respiration_rate" and stamp is not None and f.get("respiration_rate"):
            if f["respiration_rate"] > 0:
                samples.setdefault("respiration", []).append((stamp, f["respiration_rate"]))
        elif name == "weight_scale" and stamp is not None:
            kinds.add("metrics")
            day = day_of(stamp, zone)
            if f.get("weight"):
                daily.append((day, "weight", f["weight"]))
            if f.get("percent_fat"):
                daily.append((day, "body_fat", f["percent_fat"]))
    for metric, rows in samples.items():
        result.samples += store.put_samples(metric, rows, source)
        result.days.update(day_of(ts, zone) for ts, _ in rows)
    wake_day = day_of(max(sleep_times), zone) if sleep_times else None
    for day, metric, value in daily:
        day = wake_day if day == "@sleep" else day
        if day and store.put_daily(day, metric, value, source):
            result.daily += 1
            result.days.add(day)
    # Cumulative counts per activity type (a file holds only the types active in its hours): kept per type with
    # "max", the day's total is the sum of the types
    for totals, metric in ((steps, "steps"), (distance, "distance")):
        for (day, kind), value in totals.items():
            store.put_daily(day, f"{metric}_{kind}", value, source, mode="max")
        for day in {day for day, _ in totals}:
            total = sum(value for key, (value, _source, _derived) in store.daily_sources(day).items()
                        if key.startswith(f"{metric}_"))
            if store.put_daily(day, metric, total, source, mode="max"):
                result.daily += 1
            result.days.add(day)
    if not result.kind:
        result.kind = "+".join(sorted(kinds)) or "health"


# --------------------------------------------------------------------------- #
# Daily values derived from the samples
# --------------------------------------------------------------------------- #

def _day_bounds(day: str, zone) -> tuple[int, int]:
    start = datetime.fromisoformat(day).replace(tzinfo=zone)
    return to_ts(start), to_ts(start + timedelta(days=1))


def lowest_window_mean(rows: list[tuple[int, float]], window_s: int = RESTING_WINDOW_S,
                       min_samples: int = 3) -> float | None:
    """The lowest mean over any window of window_s seconds that holds at least min_samples values."""
    best = None
    left = 0
    total = 0.0
    for right, (ts, value) in enumerate(rows):
        total += value
        while ts - rows[left][0] >= window_s:
            total -= rows[left][1]
            left += 1
        count = right - left + 1
        covered = ts - rows[left][0]
        if count >= min_samples and covered >= window_s * 0.5:
            mean = total / count
            best = mean if best is None else min(best, mean)
    return best


def sleep_minutes(stages: list[tuple[int, float]]) -> dict[str, float]:
    """Minutes of each stage in a list of (start, stage code): each stage lasts until the next one; the last lasts
    the median interval, except a final "awake", which marks the wake-up (0 minutes)."""
    if not stages:
        return {}
    gaps = sorted(b[0] - a[0] for a, b in zip(stages, stages[1:]) if 0 < b[0] - a[0] <= SLEEP_SPLIT_S)
    last = gaps[len(gaps) // 2] if gaps else 60
    minutes: dict[str, float] = {}
    for index, (ts, code) in enumerate(stages):
        if index + 1 == len(stages) and int(code) == 1:
            break
        end = stages[index + 1][0] if index + 1 < len(stages) else ts + last
        span = end - ts
        if span <= 0 or span > SLEEP_SPLIT_S:
            span = last
        name = {1: "awake", 2: "light", 3: "deep", 4: "rem"}.get(int(code))
        if name:
            minutes[name] = minutes.get(name, 0.0) + span / 60
    return minutes


def night_ending(store: GarminStore, day: str) -> list[tuple[int, float]]:
    """The sleep stages of the longest sleep that ends on `day` (a sleep crossing midnight counts once)."""
    start, end = _day_bounds(day, store.zone)
    rows = store.samples("sleep_stage", start - 12 * 3600, end + 12 * 3600)       # whole sleeps around the day
    if not rows:
        return []
    sessions: list[list[tuple[int, float]]] = [[rows[0]]]
    for row in rows[1:]:
        if row[0] - sessions[-1][-1][0] > SLEEP_SPLIT_S:
            sessions.append([])
        sessions[-1].append(row)
    ending = [s for s in sessions if start <= s[-1][0] < end]
    return max(ending, key=len) if ending else []


def derive_days(store: GarminStore, days, source: str = "derived") -> None:
    """Daily values computed from the samples of these days (stored as derived: a stated value always wins)."""
    for day in sorted(set(days)):
        start, end = _day_bounds(day, store.zone)
        heart = store.samples("heart_rate", start, end)
        resting = lowest_window_mean(heart)
        if resting is not None:
            store.put_daily(day, "resting_hr", round(resting, 1), source, derived=True)
        if heart:
            store.put_daily(day, "max_hr", max(v for _, v in heart), source, derived=True)
        for metric, daily_metric in (("stress", "stress_avg"), ("spo2", "spo2_avg"),
                                     ("respiration", "respiration_avg")):
            values = [v for _, v in store.samples(metric, start, end)]
            if values:
                store.put_daily(day, daily_metric, round(sum(values) / len(values), 1), source, derived=True)
        battery = [v for _, v in store.samples("body_battery", start, end)]
        if battery:
            store.put_daily(day, "body_battery_max", max(battery), source, derived=True)
            store.put_daily(day, "body_battery_min", min(battery), source, derived=True)
        night = night_ending(store, day)
        if night:
            minutes = sleep_minutes(night)
            asleep = sum(v for k, v in minutes.items() if k != "awake")
            store.put_daily(day, "sleep_total_min", round(asleep, 1), source, derived=True)
            for stage in ("deep", "light", "rem", "awake"):
                store.put_daily(day, f"sleep_{stage}_min", round(minutes.get(stage, 0.0), 1), source, derived=True)
            hrv = [v for _, v in store.samples("hrv", night[0][0], night[-1][0] + 600)]
            if hrv:
                store.put_daily(day, "hrv_last_night", round(sum(hrv) / len(hrv), 1), source, derived=True)
