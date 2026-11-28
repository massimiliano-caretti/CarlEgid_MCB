"""
Structured workouts and training plans, computed by code (the coach of the Garmin agent).

A workout is written by the model as a small spec and turned here into FIT steps (fit_writer.py) and into the JSON of
Garmin Connect's workout service (connect.py uploads it, on confirmation):

    {"name": "4x1km", "sport": "running", "steps": [
        {"type": "warmup", "duration": "10min", "target": "z2"},
        {"repeat": 4, "steps": [{"type": "interval", "duration": "1km", "target": "pace 4:20-4:40"},
                                {"type": "recovery", "duration": "2min", "target": "open"}]},
        {"type": "cooldown", "duration": "lap"}]}

  type      warmup | active | interval | recovery | rest | cooldown
  duration  "90s" / "10min" / "1h" / "1:30" (min:s) / "400m" / "2km" / "1mi" / "300kcal" / "12 reps" / "lap" (open)
  target    "open" / "z3" (heart-rate zone) / "hr 140-150" (bpm) / "pace 4:20-4:40" (min per km) /
            "speed 25-30" (km/h) / "power 200-250" (W) / "power z3" / "cadence 85-95"
  strength  "exercise": a FIT exercise category (squat, bench_press, deadlift...), "weight_kg"

plan() builds a periodised plan (weeks of target minutes: progressive load of PLAN_PROGRESSION a week, one easier
week every DELOAD_EVERY, a taper before a race; at most two hard sessions a week, the rest easy) from the user's
recent weekly volume; each session carries a workout spec, so any session can be written as a FIT file.
"""

from __future__ import annotations

import re
from datetime import date, timedelta

from engine.domains.everyday.garmin.health_fit import EXERCISE_CATEGORIES

STEP_TYPES = {"warmup": "warmup", "active": "active", "interval": "interval", "work": "interval",
              "recovery": "recovery", "rest": "rest", "cooldown": "cooldown", "cool down": "cooldown"}
MAX_STEPS = 60
MAX_REPEAT = 99
EXERCISE_CODES = {name: code for code, name in EXERCISE_CATEGORIES.items()}

PLAN_PROGRESSION = 0.08          # weekly load increase
DELOAD_EVERY = 4                 # every 4th week is easier
DELOAD_FACTOR = 0.75
TAPER = {"5k": (0.7,), "10k": (0.7,), "half": (0.8, 0.6), "marathon": (0.8, 0.6), "base": ()}
MIN_WEEKLY_MIN = 60


class WorkoutError(ValueError):
    """The spec cannot be turned into a workout (the text says what to fix)."""


# --------------------------------------------------------------------------- #
# Parsing of durations and targets
# --------------------------------------------------------------------------- #

def _clock(text: str) -> float:
    parts = [float(p) for p in text.split(":")]
    seconds = 0.0
    for part in parts:
        seconds = seconds * 60 + part
    return seconds


MAX_UINT32, MAX_UINT16 = 0xFFFFFFFF, 0xFFFF       # all-ones = "invalid" in FIT: the largest value is one less


def parse_duration(value) -> tuple[str, float | None]:
    """(kind, value): ("time", s) / ("distance", m) / ("calories", kcal) / ("reps", n) / ("open", None)."""
    text = str(value if value is not None else "lap").strip().lower()
    if text in ("lap", "open", "lap button", "", "press lap"):
        return "open", None
    if re.fullmatch(r"\d+(:\d{1,2}){1,2}", text):
        seconds = _clock(text)
        if seconds <= 0:
            raise WorkoutError(f"duration {value!r} is zero")
        return "time", seconds
    match = re.fullmatch(r"(\d+(?:[.,]\d+)?)\s*(s|sec|secs|seconds?|min|mins|minutes?|h|hours?|m|meters?|km|mi|"
                         r"miles?|kcal|cal|reps?|x)", text)
    if not match:
        raise WorkoutError(f"duration {value!r} not understood (e.g. 90s, 10min, 400m, 2km, 12 reps, lap)")
    number, unit = float(match.group(1).replace(",", ".")), match.group(2)
    if number <= 0:
        raise WorkoutError(f"duration {value!r} is zero")
    if unit.startswith(("s",)):
        return "time", number
    if unit.startswith("min"):
        return "time", number * 60
    if unit.startswith("h"):
        return "time", number * 3600
    if unit == "km":
        return "distance", number * 1000
    if unit.startswith("mi"):
        return "distance", number * 1609.344
    if unit.startswith("m"):
        return "distance", number
    if unit in ("kcal", "cal"):
        return "calories", number
    return "reps", number


def _range(text: str, pace: bool = False) -> tuple[float, float]:
    numbers = re.findall(r"\d+:\d{2}" if pace else r"\d+(?:[.,]\d+)?", text)
    if not numbers:
        raise WorkoutError(f"target {text!r}: no numbers")
    values = [_clock(n) if pace else float(n.replace(",", ".")) for n in numbers[:2]]
    if len(values) == 1:
        values.append(values[0])
    return min(values), max(values)


def parse_target(value) -> dict:
    """{"kind": open | hr_zone | hr | pace | speed | power | power_zone | cadence, "low", "high", "zone"}."""
    if isinstance(value, dict):
        for key in ("hr_zone", "power_zone"):
            if key in value:
                return {"kind": key, "zone": int(value[key])}
        for key in ("hr", "power", "cadence", "speed"):
            if key in value:
                low, high = sorted(float(v) for v in (list(value[key]) * 2)[:2])
                return {"kind": key, "low": low, "high": high}
        if "pace" in value:
            low, high = sorted(_clock(str(v)) for v in (list(value["pace"]) * 2)[:2])
            return {"kind": "pace", "low": low, "high": high}
        return {"kind": "open"}
    text = str(value or "open").strip().lower()
    if text in ("open", "none", "", "no target"):
        return {"kind": "open"}
    zone = re.fullmatch(r"(?:hr\s*)?(?:z|zone)\s*([1-5])", text)
    if zone:
        return {"kind": "hr_zone", "zone": int(zone.group(1))}
    power_zone = re.fullmatch(r"power\s*(?:z|zone)\s*([1-7])", text)
    if power_zone:
        return {"kind": "power_zone", "zone": int(power_zone.group(1))}
    for word, kind in (("pace", "pace"), ("hr", "hr"), ("heart", "hr"), ("bpm", "hr"), ("power", "power"),
                       ("watt", "power"), ("cadence", "cadence"), ("rpm", "cadence"), ("speed", "speed"),
                       ("km/h", "speed")):
        if word in text:
            low, high = _range(text, pace=kind == "pace")
            return {"kind": kind, "low": low, "high": high}
    raise WorkoutError(f"target {value!r} not understood (e.g. z3, hr 140-150, pace 4:20-4:40, power 200-250)")


# --------------------------------------------------------------------------- #
# Spec -> FIT steps
# --------------------------------------------------------------------------- #

def _fit_target(target: dict) -> dict:
    kind = target["kind"]
    if kind == "open":
        return {"target_type": "open", "target_value": 0}
    if kind == "hr_zone":
        return {"target_type": "heart_rate", "target_value": target["zone"], "low": 0, "high": 0}
    if kind == "power_zone":
        return {"target_type": "power", "target_value": target["zone"], "low": 0, "high": 0}
    if kind == "hr":
        return {"target_type": "heart_rate", "target_value": 0, "low": round(target["low"]) + 100,
                "high": round(target["high"]) + 100}
    if kind == "power":
        return {"target_type": "power", "target_value": 0, "low": round(target["low"]) + 1000,
                "high": round(target["high"]) + 1000}
    if kind == "cadence":
        return {"target_type": "cadence", "target_value": 0, "low": round(target["low"]), "high": round(target["high"])}
    if kind == "pace":                       # seconds per km -> speed in mm/s (the slower pace is the low speed)
        if target["low"] <= 0:
            raise WorkoutError("a pace of 0:00 per km is not a pace")
        return {"target_type": "speed", "target_value": 0, "low": round(1_000_000 / target["high"]),
                "high": round(1_000_000 / target["low"])}
    if kind == "speed":                      # km/h -> mm/s
        return {"target_type": "speed", "target_value": 0, "low": round(target["low"] / 3.6 * 1000),
                "high": round(target["high"] / 3.6 * 1000)}
    raise WorkoutError(f"unknown target {kind}")


def _fit_duration(kind: str, value: float | None) -> dict:
    if kind == "open":
        return {"duration_type": "open", "duration_value": None}
    if kind == "time":
        return {"duration_type": "time", "duration_value": round(value * 1000)}
    if kind == "distance":
        return {"duration_type": "distance", "duration_value": round(value * 100)}
    if kind == "calories":
        return {"duration_type": "calories", "duration_value": round(value)}
    return {"duration_type": "reps", "duration_value": round(value)}


def fit_steps(spec_steps: list) -> list[dict]:
    """The flat FIT step list (repeat blocks become a repeat step after their children)."""
    steps: list[dict] = []

    def add(items: list, depth: int) -> None:
        if not isinstance(items, list) or not items:
            raise WorkoutError("steps must be a non-empty list")
        for item in items:
            if not isinstance(item, dict):
                raise WorkoutError(f"step {item!r} is not an object")
            if "repeat" in item:
                if depth:
                    raise WorkoutError("repeat blocks cannot be nested")
                times = int(item["repeat"])
                if not 1 <= times <= MAX_REPEAT:
                    raise WorkoutError(f"repeat must be 1-{MAX_REPEAT}")
                first = len(steps)
                add(item.get("steps") or [], depth + 1)
                steps.append({"name": item.get("name") or f"repeat x{times}",
                              "duration_type": "repeat_until_steps_cmplt", "duration_value": first,
                              "target_type": "open", "target_value": times, "intensity": "active"})
                continue
            kind = STEP_TYPES.get(str(item.get("type") or "active").lower())
            if kind is None:
                raise WorkoutError(f"step type {item.get('type')!r}: use warmup, active, interval, recovery, rest, "
                                   "cooldown")
            step = {"name": str(item.get("name") or ""), "notes": str(item.get("notes") or ""),
                    "intensity": kind}
            step.update(_fit_duration(*parse_duration(item.get("duration"))))
            step.update(_fit_target(parse_target(item.get("target"))))
            exercise = item.get("exercise")
            if exercise:
                code = EXERCISE_CODES.get(str(exercise).strip().lower().replace(" ", "_"))
                if code is None:
                    raise WorkoutError(f"exercise {exercise!r} is not a FIT exercise category "
                                       f"({', '.join(sorted(EXERCISE_CODES)[:12])}...)")
                step["exercise_category"] = code
                step["name"] = step["name"] or str(exercise)
            if item.get("weight_kg") is not None:
                step["exercise_weight_kg"] = float(item["weight_kg"])
            steps.append(step)
            if len(steps) > MAX_STEPS:
                raise WorkoutError(f"more than {MAX_STEPS} steps")

    add(spec_steps, 0)
    for step in steps:
        _check_range(step)
    return steps


def _check_range(step: dict) -> None:
    """Every number fits its FIT field (uint32 below the all-ones "invalid" value; weight in 0.01 kg on uint16)."""
    for key in ("duration_value", "target_value", "low", "high"):
        value = step.get(key)
        if value is not None and not 0 <= value < MAX_UINT32:
            raise WorkoutError(f"step {step.get('name') or ''!r}: {key.replace('_', ' ')} {value} is out of range "
                               "for a watch workout")
    weight = step.get("exercise_weight_kg")
    if weight is not None and not 0 <= weight * 100 < MAX_UINT16:
        raise WorkoutError(f"weight {weight} kg is out of range (0-655 kg)")


def workout_fit(spec: dict) -> bytes:
    from engine.domains.everyday.garmin.fit_writer import SPORT_CODES, write_workout

    sport = str(spec.get("sport") or "running").lower()
    if sport not in SPORT_CODES:
        raise WorkoutError(f"sport {sport!r}: one of {', '.join(SPORT_CODES)}")
    sub_sport = str(spec.get("sub_sport") or ("strength_training" if sport == "training" else "generic"))
    name = str(spec.get("name") or "CarlEgid workout")[:39]
    return write_workout(name, sport, fit_steps(spec.get("steps") or []), sub_sport=sub_sport)


def _pace(speed_mm_s: int) -> str:
    seconds = round(1_000_000 / speed_mm_s) if speed_mm_s else 0
    return f"{seconds // 60}:{seconds % 60:02d}"


def describe_steps(steps: list[dict]) -> list[str]:
    """One readable line per FIT step (what the user confirms before anything is sent)."""
    lines = []
    for index, step in enumerate(steps):
        if step["duration_type"] == "repeat_until_steps_cmplt":
            lines.append(f"{index + 1}. repeat steps {step['duration_value'] + 1}-{index} x{step['target_value']}")
            continue
        value = step.get("duration_value")
        duration = {"time": lambda: f"{value / 1000:g} s", "distance": lambda: f"{value / 100:g} m",
                    "calories": lambda: f"{value} kcal", "reps": lambda: f"{value} reps",
                    "open": lambda: "until lap"}[step["duration_type"]]()
        target = step.get("target_type") or "open"
        if target == "heart_rate":
            target = (f"HR zone {step['target_value']}" if step.get("target_value") else
                      f"HR {step['low'] - 100}-{step['high'] - 100} bpm")
        elif target == "power":
            target = (f"power zone {step['target_value']}" if step.get("target_value") else
                      f"power {step['low'] - 1000}-{step['high'] - 1000} W")
        elif target == "speed":
            target = (f"speed {step['low'] / 1000 * 3.6:.1f}-{step['high'] / 1000 * 3.6:.1f} km/h (pace "
                      f"{_pace(step['high'])}-{_pace(step['low'])} /km)")
        elif target == "cadence":
            target = f"cadence {step['low']}-{step['high']}"
        name = f" {step['name']}" if step.get("name") else ""
        lines.append(f"{index + 1}. {step['intensity']}{name}: {duration}, {target}")
    return lines


# --------------------------------------------------------------------------- #
# Garmin Connect workout JSON
# --------------------------------------------------------------------------- #

CONNECT_SPORTS = {"running": (1, "running"), "cycling": (2, "cycling"), "swimming": (4, "swimming"),
                  "training": (5, "strength_training"), "generic": (3, "other"), "walking": (3, "other"),
                  "hiking": (3, "other"), "rowing": (3, "other")}
CONNECT_STEP_TYPES = {"warmup": (1, "warmup"), "cooldown": (2, "cooldown"), "interval": (3, "interval"),
                      "active": (3, "interval"), "recovery": (4, "recovery"), "rest": (5, "rest")}
CONNECT_END = {"open": (1, "lap.button"), "time": (2, "time"), "distance": (3, "distance"),
               "calories": (4, "calories"), "reps": (10, "reps")}
CONNECT_TARGETS = {"open": (1, "no.target"), "power": (2, "power.zone"), "cadence": (3, "cadence"),
                   "heart_rate": (4, "heart.rate.zone"), "speed": (5, "speed.zone")}


def connect_workout(spec: dict) -> dict:
    """
    The workout in the JSON of Garmin Connect's workout service (the unofficial format the garminconnect library
    uploads; Garmin may change it). Built from the same FIT steps, so both channels carry the same workout.
    """
    sport = str(spec.get("sport") or "running").lower()
    sport_id, sport_key = CONNECT_SPORTS.get(sport, (3, "other"))
    fit_steps(spec.get("steps") or [])                                  # the same validation as the FIT file
    order = 0

    def executable(step: dict) -> dict:
        nonlocal order
        order += 1
        type_id, type_key = CONNECT_STEP_TYPES.get(step["intensity"], (3, "interval"))
        end_id, end_key = CONNECT_END[step["duration_type"]]
        value = step.get("duration_value")
        end_value = (value / 1000 if step["duration_type"] == "time" else value / 100
                     if step["duration_type"] == "distance" else value)
        target_id, target_key = CONNECT_TARGETS.get(step.get("target_type") or "open", (1, "no.target"))
        item = {"type": "ExecutableStepDTO", "stepOrder": order, "stepType": {"stepTypeId": type_id,
                "stepTypeKey": type_key}, "endCondition": {"conditionTypeId": end_id, "conditionTypeKey": end_key},
                "endConditionValue": end_value, "targetType": {"workoutTargetTypeId": target_id,
                                                               "workoutTargetTypeKey": target_key}}
        if step.get("target_value"):
            item["zoneNumber"] = step["target_value"]
        elif step.get("target_type") == "heart_rate":
            item["targetValueOne"], item["targetValueTwo"] = step["low"] - 100, step["high"] - 100
        elif step.get("target_type") == "power":
            item["targetValueOne"], item["targetValueTwo"] = step["low"] - 1000, step["high"] - 1000
        elif step.get("target_type") == "speed":
            item["targetValueOne"], item["targetValueTwo"] = step["low"] / 1000, step["high"] / 1000
        elif step.get("target_type") == "cadence":
            item["targetValueOne"], item["targetValueTwo"] = step["low"], step["high"]
        if step.get("notes"):
            item["description"] = step["notes"]
        return item

    out: list[dict] = []
    for item in spec.get("steps") or []:
        if isinstance(item, dict) and "repeat" in item:
            order += 1                                                  # the group comes before its steps
            group_order = order
            children = [executable(child) for child in fit_steps(item.get("steps") or [])]
            out.append({"type": "RepeatGroupDTO", "stepOrder": group_order,
                        "stepType": {"stepTypeId": 6, "stepTypeKey": "repeat"},
                        "numberOfIterations": int(item["repeat"]), "smartRepeat": False, "workoutSteps": children})
        else:
            out.append(executable(fit_steps([item])[0]))
    return {"workoutName": str(spec.get("name") or "CarlEgid workout"),
            "sportType": {"sportTypeId": sport_id, "sportTypeKey": sport_key},
            "workoutSegments": [{"segmentOrder": 1, "sportType": {"sportTypeId": sport_id, "sportTypeKey": sport_key},
                                 "workoutSteps": out}]}


# --------------------------------------------------------------------------- #
# Training plans
# --------------------------------------------------------------------------- #

def weekly_minutes(base: float, weeks: int, goal: str) -> list[float]:
    """Target minutes per week: +PLAN_PROGRESSION a week, every DELOAD_EVERY-th week easier, then the taper."""
    taper = TAPER.get(goal, ())
    build = max(weeks - len(taper), 1)
    minutes: list[float] = []
    base = max(float(base), MIN_WEEKLY_MIN)
    load, building = base, 0
    for week in range(1, build + 1):
        if week % DELOAD_EVERY == 0 and week != build:
            minutes.append(load * DELOAD_FACTOR)                        # an easier week: the build resumes after it
            continue
        load = base * (1 + PLAN_PROGRESSION) ** building
        building += 1
        minutes.append(load)
    peak = max(minutes)
    minutes += [peak * factor for factor in taper]
    return [round(m) for m in minutes[:weeks]]


SESSION_MIX = {2: ("long", "intervals"), 3: ("easy", "intervals", "long"), 4: ("easy", "intervals", "tempo", "long"),
               5: ("easy", "intervals", "easy", "tempo", "long"), 6: ("easy", "intervals", "easy", "tempo", "easy", "long"),
               7: ("recovery", "intervals", "easy", "tempo", "easy", "recovery", "long")}
SESSION_SHARE = {"long": 0.30, "intervals": 0.17, "tempo": 0.17}
SESSION_DAYS = {2: (2, 6), 3: (1, 3, 6), 4: (1, 3, 4, 6), 5: (0, 1, 3, 4, 6), 6: (0, 1, 2, 3, 4, 6),
                7: (0, 1, 2, 3, 4, 5, 6)}


def session_spec(kind: str, minutes: float, sport: str) -> dict:
    """The structured workout of one plan session (warm-up and cool-down around the main part)."""
    minutes = max(round(minutes), 15)
    if kind == "intervals":
        reps = max(2, min(8, (minutes - 15) // 5))
        return {"name": f"Intervals {reps}x3min", "sport": sport, "steps": [
            {"type": "warmup", "duration": "10min", "target": "z2"},
            {"repeat": reps, "steps": [{"type": "interval", "duration": "3min", "target": "z4"},
                                       {"type": "recovery", "duration": "2min", "target": "z1"}]},
            {"type": "cooldown", "duration": f"{max(minutes - 10 - reps * 5, 5)}min", "target": "z1"}]}
    if kind == "tempo":
        return {"name": f"Tempo {minutes}min", "sport": sport, "steps": [
            {"type": "warmup", "duration": "10min", "target": "z2"},
            {"type": "active", "duration": f"{max(minutes - 18, 10)}min", "target": "z3"},
            {"type": "cooldown", "duration": "8min", "target": "z1"}]}
    zone = {"long": "z2", "easy": "z2", "recovery": "z1"}.get(kind, "z2")
    return {"name": f"{kind.capitalize()} {minutes}min", "sport": sport, "steps": [
        {"type": "warmup", "duration": "5min", "target": "z1"},
        {"type": "active", "duration": f"{max(minutes - 10, 5)}min", "target": zone},
        {"type": "cooldown", "duration": "5min", "target": "z1"}]}


def plan(goal: str, weeks: int, sessions: int, base_weekly_min: float, start: date, sport: str = "running") -> dict:
    """A periodised plan: weeks with dates, target minutes and sessions (kind, minutes, zone, workout spec)."""
    goal = goal if goal in TAPER else "base"
    weeks = max(1, min(int(weeks), 30))
    sessions = max(2, min(int(sessions), 7))
    start = start - timedelta(days=start.weekday())                     # plans start on a Monday
    kinds = SESSION_MIX[sessions]
    easy_share = (1 - sum(SESSION_SHARE.get(k, 0) for k in kinds)) / max(1, sum(k not in SESSION_SHARE for k in kinds))
    result = {"goal": goal, "sport": sport, "weeks": [], "base_weekly_min": round(base_weekly_min),
              "rules": f"+{PLAN_PROGRESSION:.0%} a week, every {DELOAD_EVERY}th week x{DELOAD_FACTOR}, "
                       f"taper {TAPER[goal] or 'none'}, at most two hard sessions a week"}
    for number, total in enumerate(weekly_minutes(base_weekly_min, weeks, goal), 1):
        monday = start + timedelta(weeks=number - 1)
        week = {"week": number, "start": monday.isoformat(), "minutes": total, "sessions": []}
        for kind, offset in zip(kinds, SESSION_DAYS[sessions]):
            minutes = round(total * SESSION_SHARE.get(kind, easy_share))
            week["sessions"].append({"date": (monday + timedelta(days=offset)).isoformat(), "kind": kind,
                                     "minutes": minutes, "workout": session_spec(kind, minutes, sport)})
        result["weeks"].append(week)
    return result
