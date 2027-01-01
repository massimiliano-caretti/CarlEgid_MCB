"""
Workout and health exports read into one shape.

A set is a dict: {"date": "YYYY-MM-DD", "exercise": str, "weight_kg": float | None, "reps": int | None,
"rpe": float | None, "set_index": int, "workout": str, "source": str} (+ "seconds", "distance_m" when given).

  Strong CSV        Date, Workout Name, Exercise Name, Set Order, Weight, Reps, Distance, Seconds, RPE (comma or
                    semicolon); the weight unit is the app's setting (argument `unit`, default fitness.units), the
                    distance is in km (miles when the unit is pounds)
  Hevy CSV          title, start_time, exercise_title, set_index, set_type, weight_kg | weight_lbs, reps,
                    distance_km, duration_seconds, rpe (warm-up sets are kept and marked)
  FitNotes CSV      Date, Exercise, Category, Weight (kgs) | Weight (lbs) | Weight + Weight Unit, Reps, Distance, Time
  generic CSV       date, exercise, weight (or weight_kg / weight_lb), reps, rpe: the log CarlEgid writes too
  Garmin FIT        the "set" messages of a strength activity (engine/formats/geodata/fit.py; the exercise categories of
                    engine/domains/everyday/garmin/health_fit.py when the Garmin package is present)
  Apple Health      export.xml, STREAMED (iterparse, every element cleared after use: exports of several GB work in
                    little memory): the Records of the chosen types aggregated per day (sum for the cumulative ones,
                    mean / min / max for the others) and the Workouts; a document declaring entities is refused

Pounds are converted to kilograms (1 lb = 0.45359237 kg). Rows that cannot be read are counted, never guessed.
"""

from __future__ import annotations

import csv
import io
import re
from collections import defaultdict
from datetime import datetime
from pathlib import Path

LB_KG = 0.45359237
MILE_M = 1609.344
FORMATS = ("strong", "hevy", "fitnotes", "generic", "fit", "apple_health")
# Apple Health record types read by default (HKQuantityTypeIdentifier...) and how a day is aggregated
APPLE_TYPES = {
    "BodyMass": "last", "BodyFatPercentage": "last", "LeanBodyMass": "last", "Height": "last",
    "RestingHeartRate": "mean", "HeartRate": "mean", "HeartRateVariabilitySDNN": "mean", "VO2Max": "last",
    "StepCount": "sum", "ActiveEnergyBurned": "sum", "BasalEnergyBurned": "sum", "DistanceWalkingRunning": "sum",
    "DietaryEnergyConsumed": "sum", "DietaryProtein": "sum", "DietaryCarbohydrates": "sum", "DietaryFatTotal": "sum",
    "WaistCircumference": "last",
}
APPLE_PREFIX = "HKQuantityTypeIdentifier"
HEAD_BYTES = 256 * 1024


class ImportFailure(ValueError):
    """The file is not one of the formats read here (the text says why)."""


def _number(value) -> float | None:
    text = str(value if value is not None else "").strip().replace(",", ".")
    if not text:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def _int(value) -> int | None:
    number = _number(value)
    return int(round(number)) if number is not None else None


def _day(text: str) -> str:
    """ISO day of the date forms of the apps ("2026-10-01 18:30:00", "1 Oct 2026, 18:30", "2026-10-01")."""
    text = str(text or "").strip()
    for pattern in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d", "%d %b %Y, %H:%M", "%d %b %Y %H:%M",
                    "%b %d, %Y, %I:%M %p", "%d/%m/%Y", "%Y/%m/%d"):
        try:
            return datetime.strptime(text, pattern).date().isoformat()
        except ValueError:
            continue
    match = re.match(r"(\d{4}-\d{2}-\d{2})", text)
    if match:
        return match.group(1)
    raise ValueError(f"unreadable date {text!r}")


def _kg(value, unit: str) -> float | None:
    number = _number(value)
    if number is None:
        return None
    return round(number * LB_KG, 3) if unit.lower().startswith("lb") else number


def _reader(text: str) -> csv.DictReader:
    sample = text[:4096]
    delimiter = ";" if sample.count(";") > sample.count(",") else ","
    return csv.DictReader(io.StringIO(text), delimiter=delimiter)


def detect_csv(header: list[str]) -> str:
    names = {h.strip().strip('"').lower() for h in header}
    if {"exercise_title", "set_index"} <= names:
        return "hevy"
    if {"exercise name", "set order"} <= names:
        return "strong"
    if "exercise" in names and "category" in names and any(n.startswith("weight") for n in names):
        return "fitnotes"
    if {"date", "exercise", "reps"} <= names:
        return "generic"
    raise ImportFailure("CSV not recognised: expected a Strong, Hevy or FitNotes export, or columns date, exercise, "
                        "weight, reps")


def read_csv_text(text: str, unit: str = "kg", fmt: str = "") -> tuple[list[dict], dict]:
    """(sets, report) of a workout app's CSV export."""
    text = text.lstrip("﻿")
    reader = _reader(text)
    try:
        header = reader.fieldnames or []
        records = list(reader)
    except csv.Error as exc:                     # a field over the csv limit, a NUL byte...
        raise ImportFailure(f"unreadable CSV: {exc}") from None
    fmt = fmt or detect_csv(header)
    lower = {h.lower().strip(): h for h in header}

    def get(row: dict, *names: str):
        for name in names:
            key = lower.get(name)
            if key is not None and row.get(key) not in (None, ""):
                return row.get(key)
        return None

    sets, skipped = [], 0
    counter: dict[tuple[str, str], int] = defaultdict(int)
    for row in records:
        try:
            if fmt == "hevy":
                day = _day(get(row, "start_time") or "")
                exercise = get(row, "exercise_title")
                weight = _number(get(row, "weight_kg"))
                if weight is None and get(row, "weight_lbs") is not None:
                    weight = _kg(get(row, "weight_lbs"), "lb")
                item = {"workout": get(row, "title") or "", "set_index": _int(get(row, "set_index")),
                        "set_type": get(row, "set_type") or "normal",
                        "seconds": _number(get(row, "duration_seconds")),
                        "distance_m": ((_number(get(row, "distance_km")) or 0) * 1000
                                       or (_number(get(row, "distance_miles")) or 0) * MILE_M or None)}
            elif fmt == "strong":
                day = _day(get(row, "date") or "")
                exercise = get(row, "exercise name")
                weight = _kg(get(row, "weight"), get(row, "weight unit") or unit)
                # Strong writes the distance in the app's unit: km with kg, miles with pounds (not metres)
                distance = _number(get(row, "distance"))
                metres_per_unit = MILE_M if (get(row, "weight unit") or unit).lower().startswith("lb") else 1000.0
                item = {"workout": get(row, "workout name") or "", "set_index": _int(get(row, "set order")),
                        "seconds": _number(get(row, "seconds")),
                        "distance_m": round(distance * metres_per_unit, 1) if distance is not None else None}
            elif fmt == "fitnotes":
                day = _day(get(row, "date") or "")
                exercise = get(row, "exercise")
                if get(row, "weight (kgs)", "weight (kg)") is not None:
                    weight = _number(get(row, "weight (kgs)", "weight (kg)"))
                elif get(row, "weight (lbs)", "weight (lb)") is not None:
                    weight = _kg(get(row, "weight (lbs)", "weight (lb)"), "lb")
                else:
                    weight = _kg(get(row, "weight"), get(row, "weight unit") or unit)
                item = {"workout": get(row, "category") or "", "set_index": None}
            else:
                day = _day(get(row, "date") or "")
                exercise = get(row, "exercise")
                if get(row, "weight_kg") is not None:
                    weight = _number(get(row, "weight_kg"))
                elif get(row, "weight_lb", "weight_lbs") is not None:
                    weight = _kg(get(row, "weight_lb", "weight_lbs"), "lb")
                else:
                    weight = _kg(get(row, "weight"), get(row, "unit") or unit)
                item = {"workout": get(row, "workout") or "", "set_index": _int(get(row, "set", "set_index"))}
            if not exercise:
                skipped += 1
                continue
            counter[(day, exercise)] += 1
            item.update({"date": day, "exercise": str(exercise).strip(), "weight_kg": weight,
                         "reps": _int(get(row, "reps")), "rpe": _number(get(row, "rpe")), "source": fmt})
            if item.get("set_index") is None:
                item["set_index"] = counter[(day, exercise)]
            sets.append({k: v for k, v in item.items() if v is not None and v != ""})
        except ValueError:
            skipped += 1
    return sets, {"format": fmt, "sets": len(sets), "skipped_rows": skipped}


def read_fit_sets(path: Path) -> tuple[list[dict], dict]:
    """The active sets of a Garmin strength activity (.fit)."""
    from engine.formats.geodata.fit import parse_fit

    fit = parse_fit(Path(path).read_bytes())
    try:
        from engine.domains.everyday.garmin.health_fit import strength_sets
        raw = strength_sets(fit)
    except ImportError:                                    # Garmin package absent: the categories stay numbers
        raw = []
        for message in fit.of("set"):
            f = message.fields
            if f.get("set_type") not in (None, "active", 1):
                continue
            stamp = f.get("start_time") or f.get("timestamp")
            raw.append({"start": stamp.timestamp() if hasattr(stamp, "timestamp") else None,
                        "exercise": f"category_{f.get('category')}", "reps": f.get("repetitions"),
                        "weight_kg": f.get("weight"), "duration_s": f.get("duration")})
    sets = []
    for index, item in enumerate(raw, 1):
        start = item.get("start")
        day = datetime.fromtimestamp(start).date().isoformat() if start else ""
        sets.append({k: v for k, v in {"date": day, "exercise": str(item.get("exercise") or "unknown"),
                                      "weight_kg": item.get("weight_kg"), "reps": item.get("reps"),
                                      "seconds": item.get("duration_s"), "set_index": index,
                                      "source": "garmin_fit"}.items() if v not in (None, "")})
    return sets, {"format": "fit", "sets": len(sets), "skipped_rows": 0}


def _check_head(path: Path) -> None:
    with open(path, "rb") as handle:
        head = handle.read(HEAD_BYTES)
    if b"<!ENTITY" in head:
        raise ImportFailure("the XML declares entities: refused (not an Apple Health export)")
    if b"<HealthData" not in head:
        raise ImportFailure("not an Apple Health export.xml (no HealthData element)")


def read_apple_health(path: Path, types: tuple[str, ...] = (), start: str = "", end: str = "",
                      max_workouts: int = 2000) -> dict:
    """
    {"daily": {type: {day: value}}, "units": {type: unit}, "workouts": [...], "records": n} of an Apple Health
    export.xml, streamed. `types` are short names (BodyMass) or full identifiers; default APPLE_TYPES.
    """
    from xml.etree.ElementTree import iterparse

    path = Path(path)
    _check_head(path)
    wanted = {t.replace(APPLE_PREFIX, ""): APPLE_TYPES.get(t.replace(APPLE_PREFIX, ""), "mean") for t in types} \
        if types else dict(APPLE_TYPES)
    sums: dict[str, dict[str, list[float]]] = defaultdict(lambda: defaultdict(list))
    units: dict[str, str] = {}
    workouts: list[dict] = []
    records = 0
    root = None
    for event, element in iterparse(str(path), events=("start", "end")):
        if event == "start":
            root = element if root is None else root
            continue
        tag = element.tag
        if root is not None and tag in ("Record", "Workout") and records % 1000 == 0:
            root.clear()                                   # the processed (cleared) children are dropped too
        if tag == "Record":
            records += 1
            kind = str(element.get("type") or "").replace(APPLE_PREFIX, "")
            if kind in wanted:
                day = str(element.get("startDate") or "")[:10]
                value = _number(element.get("value"))
                if value is not None and day and (not start or day >= start) and (not end or day <= end):
                    sums[kind][day].append(value)
                    units.setdefault(kind, str(element.get("unit") or ""))
            element.clear()
        elif tag == "Workout":
            day = str(element.get("startDate") or "")[:10]
            if len(workouts) < max_workouts and (not start or day >= start) and (not end or day <= end):
                workouts.append({"date": day,
                                 "type": str(element.get("workoutActivityType") or "").replace("HKWorkoutActivityType", ""),
                                 "duration": _number(element.get("duration")),
                                 "duration_unit": element.get("durationUnit") or "",
                                 "energy": _number(element.get("totalEnergyBurned")),
                                 "energy_unit": element.get("totalEnergyBurnedUnit") or ""})
            element.clear()
        elif tag in ("ActivitySummary", "Correlation", "ClinicalRecord"):
            element.clear()
    daily: dict[str, dict[str, float]] = {}
    for kind, days in sums.items():
        mode = wanted.get(kind, "mean")
        daily[kind] = {day: round(sum(v) if mode == "sum" else v[-1] if mode == "last" else sum(v) / len(v), 3)
                       for day, v in sorted(days.items())}
    return {"daily": daily, "units": units, "workouts": workouts, "records": records}


def read_file(path: Path, unit: str = "kg", fmt: str = "") -> tuple[list[dict], dict]:
    """Sets of a workout export (CSV of the apps, generic CSV, Garmin FIT)."""
    path = Path(path)
    suffix = path.suffix.lower()
    if fmt == "fit" or suffix == ".fit":
        return read_fit_sets(path)
    if suffix in (".csv", ".txt", ".tsv") or fmt in ("strong", "hevy", "fitnotes", "generic"):
        text = path.read_bytes().decode("utf-8", errors="replace")
        return read_csv_text(text, unit, fmt if fmt in ("strong", "hevy", "fitnotes", "generic") else "")
    raise ImportFailure(f"{path.name}: workout exports are read from CSV (Strong, Hevy, FitNotes, generic) or Garmin "
                        "FIT; Apple Health export.xml has its own action")
