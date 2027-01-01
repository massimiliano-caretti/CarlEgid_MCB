"""
Endurance training and daily readiness, computed by code (the Fitness agent's fitness_endurance / fitness_readiness):

  couch to 5K     the NHS "Couch to 5K" nine-week run / walk progression, three sessions a week
  running plans   5K, 10K, half marathon, marathon: weekly volume from the current one to a peak by level, rising at
                  most 10% a week, a cut-back week (80%) every fourth week, a taper before the race (two weeks; three
                  for the marathon: 75 / 60 / 40%); a long run of about 30% of the week (capped per distance), one
                  quality session for intermediate and advanced runners (intervals and tempo alternated), the rest
                  easy, so about 80% of the volume is easy (the 80 / 20 intensity distribution)
  race times      Riegel's formula T2 = T1 x (D2 / D1)^1.06 from one recent race: predictions and paces per km
  readiness       today's sleep, HRV (rMSSD, on the log scale) and resting HR against the person's own baseline of
                  the previous days (at least 7): HRV below the baseline's mean - 1 SD or a 7-day HRV mean below its
                  normal range (mean ± 0.5 SD), resting HR 5+ bpm above baseline, sleep under 7 h (under 6 h: a
                  stronger flag), the acute:chronic load ratio when given -> green / amber / red with the reasons

Templates and heuristics computed by code, never medical advice: the playbook tells the agent to adapt them and to
send the user to a doctor for symptoms (chest pain, fainting, unusual breathlessness).
"""

from __future__ import annotations

import csv
import math
import statistics
from datetime import date
from pathlib import Path

LEVELS = ("beginner", "intermediate", "advanced")
RACES_KM = {"5k": 5.0, "10k": 10.0, "half_marathon": 21.0975, "marathon": 42.195}
DEFAULT_WEEKS = {"5k": 8, "10k": 10, "half_marathon": 12, "marathon": 16}
PEAK_KM = {"5k": (25, 35, 50), "10k": (30, 45, 60), "half_marathon": (40, 55, 70), "marathon": (50, 65, 85)}
START_KM = (10, 25, 40)
LONG_RUN_CAP_KM = {"5k": 12, "10k": 16, "half_marathon": 21, "marathon": 32}
LONG_RUN_SHARE = 0.30
CUTBACK_EVERY = 4
MAX_WEEKLY_RISE = 0.10
RIEGEL_EXPONENT = 1.06
# NHS Couch to 5K: per week, the three sessions as (run, walk) blocks in minutes (warm-up / cool-down walks of 5 min)
C25K = (
    [[(1, 1.5)] * 8] * 3,
    [[(1.5, 2)] * 6] * 3,
    [[(1.5, 1.5), (3, 3), (1.5, 1.5), (3, 0)]] * 3,
    [[(3, 1.5), (5, 2.5), (3, 1.5), (5, 0)]] * 3,
    [[(5, 3), (5, 3), (5, 0)], [(8, 5), (8, 0)], [(20, 0)]],
    [[(5, 3), (8, 3), (5, 0)], [(10, 3), (10, 0)], [(25, 0)]],
    [[(25, 0)]] * 3,
    [[(28, 0)]] * 3,
    [[(30, 0)]] * 3,
)


class EnduranceError(ValueError):
    pass


# --------------------------------------------------------------------------- #
# Race predictions
# --------------------------------------------------------------------------- #

def _clock(seconds: float) -> str:
    seconds = int(round(seconds))
    return f"{seconds // 3600}:{seconds % 3600 // 60:02d}:{seconds % 60:02d}"


def parse_duration(text) -> float:
    """Seconds from "25:30", "1:45:00" or a number of minutes."""
    if isinstance(text, (int, float)):
        return float(text) * 60
    parts = str(text).strip().split(":")
    try:
        values = [float(p) for p in parts]
    except ValueError:
        raise EnduranceError(f"time {text!r}: use mm:ss or h:mm:ss") from None
    if len(values) == 1:
        return values[0] * 60
    seconds = 0.0
    for value in values:
        seconds = seconds * 60 + value
    return seconds


def race_predictions(distance_km: float, time) -> dict:
    """Riegel: equivalent times and paces at the standard distances from one race result."""
    distance_km, seconds = float(distance_km), parse_duration(time)
    if distance_km <= 0 or seconds <= 0:
        raise EnduranceError("give a positive distance and time")
    rows = []
    for name, km in RACES_KM.items():
        predicted = seconds * (km / distance_km) ** RIEGEL_EXPONENT
        rows.append({"race": name, "time": _clock(predicted), "pace_per_km": _clock(predicted / km)[2:]})
    return {"from": {"distance_km": distance_km, "time": _clock(seconds), "pace_per_km": _clock(seconds / distance_km)[2:]},
            "method": f"Riegel T2 = T1 x (D2 / D1)^{RIEGEL_EXPONENT} (less reliable beyond 4x the distance run, and "
                      "for the marathon without long-run training)",
            "predictions": rows}


# --------------------------------------------------------------------------- #
# Plans
# --------------------------------------------------------------------------- #

def couch_to_5k() -> dict:
    weeks = []
    for number, sessions in enumerate(C25K, start=1):
        rows = []
        for index, blocks in enumerate(sessions, start=1):
            run = sum(r for r, _ in blocks)
            total = sum(r + w for r, w in blocks)
            parts: list[tuple[str, int]] = []
            for r, w in blocks:
                piece = f"run {r:g} min" + (f", walk {w:g} min" if w else "")
                if parts and parts[-1][0] == piece:
                    parts[-1] = (piece, parts[-1][1] + 1)
                else:
                    parts.append((piece, 1))
            text = " + ".join(f"{n} x ({p})" if n > 1 else p for p, n in parts)
            rows.append({"session": index, "blocks": text, "running_min": run, "total_min": total + 10})
        weeks.append({"week": number, "sessions": rows})
    return {"goal": "couch_to_5k", "days_per_week": 3, "weeks": len(weeks), "plan": weeks,
            "notes": ["The NHS Couch to 5K progression: 5 min brisk walk before and after every session; a rest day "
                      "between sessions; repeat a week whenever it felt too hard."]}


def running_plan(goal: str, level: str = "beginner", days: int = 4, weeks: int | None = None,
                 current_km: float | None = None) -> dict:
    goal = str(goal or "").lower().replace(" ", "_").replace("-", "_")
    goal = {"half": "half_marathon", "mezza": "half_marathon", "maratona": "marathon", "5km": "5k",
            "10km": "10k"}.get(goal, goal)
    if goal in ("couch_to_5k", "c25k"):
        return couch_to_5k()
    if goal not in RACES_KM:
        raise EnduranceError("goal: couch_to_5k, 5k, 10k, half_marathon or marathon")
    if level not in LEVELS:
        raise EnduranceError("level: beginner, intermediate or advanced")
    days = int(days)
    if not 3 <= days <= 6:
        raise EnduranceError("days per week: 3-6")
    weeks = int(weeks or DEFAULT_WEEKS[goal])
    taper = 3 if goal == "marathon" else 2
    if not taper + 3 <= weeks <= 30:
        raise EnduranceError(f"weeks: {taper + 3}-30 for this goal")
    rank = LEVELS.index(level)
    peak = float(PEAK_KM[goal][rank])
    start = float(current_km if current_km is not None else START_KM[rank])
    if start <= 0:
        raise EnduranceError("current weekly volume must be positive")
    notes = []
    if start * (1 + MAX_WEEKLY_RISE) ** (weeks - taper - 1) < peak * 0.999:
        reachable = start * (1 + MAX_WEEKLY_RISE) ** (weeks - taper - 1)
        notes.append(f"Peak lowered to {reachable:.0f} km: from {start:g} km a week the volume may rise at most "
                     f"{MAX_WEEKLY_RISE:.0%} a week in {weeks - taper} build weeks (a longer plan reaches "
                     f"{peak:g} km).")
        peak = reachable
    peak = round(max(peak, start), 1)
    volumes, previous_full = [], start
    for week in range(1, weeks - taper + 1):
        target = round(min(peak, previous_full * (1 + MAX_WEEKLY_RISE)) if week > 1 else min(peak, start), 1)
        if week % CUTBACK_EVERY == 0 and week < weeks - taper:
            volumes.append((round(target * 0.8, 1), "cut-back"))
            continue
        previous_full = target
        volumes.append((round(target, 1), "build" if target < peak else "peak"))
    for share in ((0.75, 0.60, 0.40) if taper == 3 else (0.70, 0.45)):
        volumes.append((round(peak * share, 1), "taper"))
    plan = []
    for number, (km, phase) in enumerate(volumes, start=1):
        race_week = number == len(volumes)
        long_run = min(LONG_RUN_CAP_KM[goal], km * LONG_RUN_SHARE)
        quality = 0.0 if level == "beginner" or race_week else round(km * 0.15, 1)
        kind = "intervals at 5K pace" if number % 2 else "tempo at threshold"
        if race_week:
            race = RACES_KM[goal]
            sessions = [{"session": "race", "km": round(race, 1), "intensity": "race pace"}]
            easy_total = round(km * 0.5, 1)                 # short easy runs before the race
            km = round(race + easy_total, 1)
        else:
            sessions = [{"session": "long run", "km": round(long_run, 1), "intensity": "easy (Z2)"}]
            if quality:
                sessions.append({"session": kind, "km": quality, "intensity": "Z4-Z5 with warm-up and cool-down"})
            easy_total = km - long_run - quality
        runs_left = days - len(sessions)
        if runs_left > 0 and easy_total > 0.05:
            each = round(easy_total / runs_left, 1)
            sessions += [{"session": "easy run", "km": each, "intensity": "easy (Z1-Z2)"} for _ in range(runs_left)]
        if level == "beginner" and not race_week and len(sessions) > 1:
            sessions[-1]["session"] = "easy run + 4-6 strides of 20 s"
        easy_km = sum(s["km"] for s in sessions if "easy" in s["intensity"])
        plan.append({"week": number, "phase": phase, "km": km, "easy_share": min(1.0, round(easy_km / km, 2)) if km else 1,
                     "sessions": sessions})
    notes += [f"Volume rises at most {MAX_WEEKLY_RISE:.0%} a week; a cut-back week every {CUTBACK_EVERY}; taper "
              f"{taper} weeks.", "About 80% of the running is easy (you can talk in full sentences)."]
    return {"goal": goal, "level": level, "days_per_week": days, "weeks": len(plan), "start_km": start,
            "peak_km": round(peak, 1), "plan": plan, "notes": notes}


def plan_markdown(plan: dict) -> str:
    lines = [f"Plan: {plan['goal']}" + (f", {plan['level']}" if plan.get("level") else "") + f", {plan['days_per_week']} days / week, "
             f"{plan['weeks']} weeks" + (f", {plan['start_km']:g} -> {plan['peak_km']:g} km / week"
                                         if "peak_km" in plan else "")]
    for week in plan["plan"]:
        if "km" in week:
            lines.append(f"- Week {week['week']} ({week['phase']}, {week['km']:g} km, easy {week['easy_share']:.0%}): "
                         + "; ".join(f"{s['session']} {s['km']:g} km ({s['intensity']})" if s["km"] else s["session"]
                                     for s in week["sessions"]))
        else:
            lines.append(f"- Week {week['week']}: " + " | ".join(
                f"{s['blocks']} ({s['total_min']:g} min)" for s in week["sessions"]))
    lines += [f"- {note}" for note in plan["notes"]]
    return "\n".join(lines)


# --------------------------------------------------------------------------- #
# Readiness
# --------------------------------------------------------------------------- #

def read_rows(path: Path) -> list[dict]:
    """Daily rows from a CSV with date and any of sleep_h / hrv_ms / resting_hr (case-insensitive headers)."""
    aliases = {"sleep_h": ("sleep_h", "sleep", "sleep_hours", "sonno"), "hrv_ms": ("hrv_ms", "hrv", "rmssd"),
               "resting_hr": ("resting_hr", "rhr", "resting heart rate", "fc_riposo"), "date": ("date", "data", "day")}
    text = Path(path).read_text(encoding="utf-8-sig", errors="replace")
    try:
        dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t")
    except csv.Error:                            # one column, or not a table
        dialect = csv.excel
    try:
        records = list(csv.DictReader(text.splitlines(), dialect=dialect))
    except csv.Error as exc:                     # a field over the csv limit, a NUL byte...
        raise EnduranceError(f"unreadable table: {exc}") from None
    rows = []
    for raw in records:
        lowered = {str(k or "").strip().lower(): v for k, v in raw.items()}
        row = {}
        for key, names in aliases.items():
            for name in names:
                if lowered.get(name) not in (None, ""):
                    row[key] = lowered[name]
                    break
        rows.append(row)
    return rows


def _number(value) -> float | None:
    if value in (None, ""):
        return None
    try:
        result = float(str(value).replace(",", "."))
    except ValueError:
        return None
    return result if math.isfinite(result) else None


def readiness(rows: list[dict], acwr: float | None = None) -> dict:
    """Today's (the last row's) readiness against the baseline of the previous rows."""
    clean = []
    for row in rows:
        day = row.get("date")
        try:
            day = date.fromisoformat(str(day)[:10]) if day else None
        except ValueError:
            raise EnduranceError(f"date {day!r}: use YYYY-MM-DD") from None
        clean.append({"date": day, "sleep_h": _number(row.get("sleep_h")), "hrv_ms": _number(row.get("hrv_ms")),
                      "resting_hr": _number(row.get("resting_hr"))})
    if any(r["date"] for r in clean):
        clean.sort(key=lambda r: r["date"] or date.min)
    if len(clean) < 8:
        raise EnduranceError("give at least 8 days (7 of baseline + today)")
    today, history = clean[-1], clean[:-1][-60:]
    flags, details = [], {}
    hrv_history = [math.log(r["hrv_ms"]) for r in history if r["hrv_ms"] and r["hrv_ms"] > 0]
    if today["hrv_ms"] and today["hrv_ms"] > 0 and len(hrv_history) >= 7:
        mean, sd = statistics.fmean(hrv_history), statistics.stdev(hrv_history)
        recent = [math.log(r["hrv_ms"]) for r in clean[-7:] if r["hrv_ms"] and r["hrv_ms"] > 0]
        rolling = statistics.fmean(recent)
        today_ln = math.log(today["hrv_ms"])
        details["hrv"] = {"today_ms": today["hrv_ms"], "baseline_ms": round(math.exp(mean), 1),
                          "normal_range_ms": [round(math.exp(mean - 0.5 * sd), 1), round(math.exp(mean + 0.5 * sd), 1)],
                          "rolling_7d_ms": round(math.exp(rolling), 1)}
        if today_ln < mean - sd:
            flags.append(("red", "HRV today is more than 1 SD below your baseline"))
        elif rolling < mean - 0.5 * sd:
            flags.append(("amber", "the 7-day HRV average is below your normal range"))
    rhr_history = [r["resting_hr"] for r in history if r["resting_hr"]]
    if today["resting_hr"] and len(rhr_history) >= 7:
        baseline = statistics.fmean(rhr_history)
        details["resting_hr"] = {"today_bpm": today["resting_hr"], "baseline_bpm": round(baseline, 1),
                                 "difference_bpm": round(today["resting_hr"] - baseline, 1)}
        if today["resting_hr"] - baseline >= 10:
            flags.append(("red", "resting heart rate 10+ bpm above your baseline"))
        elif today["resting_hr"] - baseline >= 5:
            flags.append(("amber", "resting heart rate 5+ bpm above your baseline"))
    if today["sleep_h"] is not None:
        sleep_week = [r["sleep_h"] for r in clean[-7:] if r["sleep_h"] is not None]
        details["sleep"] = {"last_night_h": today["sleep_h"], "average_7d_h": round(statistics.fmean(sleep_week), 2)}
        if today["sleep_h"] < 6:
            flags.append(("amber", "less than 6 h of sleep last night"))
        elif today["sleep_h"] < 7:
            flags.append(("amber", "less than 7 h of sleep last night"))
    if acwr is not None:
        details["acwr"] = acwr
        if acwr > 1.5:
            flags.append(("red", f"training load spike (acute:chronic {acwr:.2f} > 1.5)"))
        elif acwr > 1.3:
            flags.append(("amber", f"training load rising fast (acute:chronic {acwr:.2f})"))
    if not details:
        raise EnduranceError("no usable HRV, resting HR or sleep values")
    reds = sum(1 for level, _ in flags if level == "red")
    ambers = len(flags) - reds
    status = "red" if reds or ambers >= 3 else "amber" if ambers else "green"
    advice = {"green": "train as planned", "amber": "keep the session but lower the intensity or the volume",
              "red": "rest or an easy recovery session today"}[status]
    return {"date": str(today["date"] or "last row"), "status": status, "suggestion": advice,
            "reasons": [text for _, text in flags] or ["all values within your usual range"], "details": details,
            "method": "your own baseline of the previous days (up to 60): HRV on the log scale (normal range mean ± "
                      "0.5 SD, a drop beyond 1 SD), resting HR + 5 / + 10 bpm, sleep 7 h; a heuristic, not a "
                      "diagnosis"}

