"""
Programme generator: a deterministic training plan from the goal, the level, the days per week and the equipment.

  split          2-3 days full body (A / B alternated), 4 upper / lower, 5 upper / lower / push / pull / legs, 6 push /
                 pull / legs twice
  exercises      each slot of a day (a movement pattern or a muscle) takes the first exercise of the library that fits
                 the equipment and the level, rotating between days that repeat a slot so the week has variety
  weekly sets    a target per muscle by goal and level (hypertrophy: 10 / 14 / 18 hard sets per muscle per week for
                 beginner / intermediate / advanced, within the 10-20 range of the dose-response studies; strength and
                 fat loss lower); a primary muscle counts 1 set, a secondary one 0.5; the sets of each slot are scaled
                 toward the target (2-5 sets per exercise) and the result per muscle is reported
  intensity      repetitions and RPE (with RIR = 10 - RPE) per goal and slot type (compound / isolation)
  periodisation  linear (RPE rising week by week), undulating (heavy / moderate / light days), block
                 (accumulation, intensification, realization); a deload week every N weeks (sets x 0.6, RPE - 2)
  outputs        the plan as data, a Markdown summary, an Excel workbook (openpyxl, one sheet per week) and an iCalendar
                 .ics file with the sessions on the chosen weekdays

It is a template computed by code: the playbook tells the agent to adapt it to the user's injuries, preferences and
recovery, and to say that it is not medical advice.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from engine.domains.everyday.fitness.exercises import BUILTIN, LEVELS, Exercise, available

GOALS = ("hypertrophy", "strength", "recomposition", "fat_loss", "general")
PERIODISATIONS = ("linear", "undulating", "block")
DEFAULT_PERIODISATION = {"beginner": "linear", "intermediate": "undulating", "advanced": "block"}
DELOAD_EVERY = {"beginner": 6, "intermediate": 5, "advanced": 4}
WEEKLY_SETS = {
    "hypertrophy": {"beginner": 10, "intermediate": 14, "advanced": 18},
    "strength": {"beginner": 8, "intermediate": 10, "advanced": 12},
    "recomposition": {"beginner": 9, "intermediate": 12, "advanced": 15},
    "fat_loss": {"beginner": 8, "intermediate": 10, "advanced": 12},
    "general": {"beginner": 8, "intermediate": 10, "advanced": 12},
}
# (compound reps, compound RPE, isolation reps, isolation RPE)
INTENSITY = {
    "hypertrophy": ("6-10", 8.0, "10-15", 8.5),
    "strength": ("3-5", 8.0, "6-10", 8.0),
    "recomposition": ("6-10", 8.0, "10-15", 8.0),
    "fat_loss": ("8-12", 7.5, "12-15", 8.0),
    "general": ("8-12", 7.5, "10-15", 7.5),
}
UNDULATING_DAYS = (("heavy", "4-6", 8.5), ("moderate", "8-10", 8.0), ("light", "12-15", 7.5))
BLOCK_PHASES = (("accumulation", 0.4, 1.1, "8-12", 7.5), ("intensification", 0.4, 0.9, "4-8", 8.5),
                ("realization", 0.2, 0.7, "2-5", 9.0))
MAJOR_MUSCLES = ("chest", "lats", "upper_back", "shoulders", "biceps", "triceps", "quads", "hamstrings", "glutes",
                 "calves", "abs")
# A slot: ("pattern:<p>" or "muscle:<m>", compound?)
FULL_A = ("pattern:squat", "pattern:push_h", "pattern:pull_v", "pattern:hinge", "muscle:shoulders", "pattern:core")
FULL_B = ("pattern:hinge", "pattern:push_v", "pattern:pull_h", "pattern:lunge", "muscle:biceps", "muscle:triceps")
UPPER = ("pattern:push_h", "pattern:pull_h", "pattern:push_v", "pattern:pull_v", "muscle:biceps", "muscle:triceps",
         "muscle:rear_delts")
LOWER = ("pattern:squat", "pattern:hinge", "pattern:lunge", "muscle:hamstrings", "muscle:calves", "pattern:core")
PUSH = ("pattern:push_h", "pattern:push_v", "muscle:chest", "muscle:shoulders", "muscle:triceps")
PULL = ("pattern:pull_v", "pattern:pull_h", "muscle:rear_delts", "muscle:biceps", "muscle:forearms")
LEGS = ("pattern:squat", "pattern:hinge", "pattern:lunge", "muscle:hamstrings", "muscle:calves", "pattern:core")
SPLITS = {
    2: (("Full body A", FULL_A), ("Full body B", FULL_B)),
    3: (("Full body A", FULL_A), ("Full body B", FULL_B), ("Full body A", FULL_A)),
    4: (("Upper", UPPER), ("Lower", LOWER), ("Upper", UPPER), ("Lower", LOWER)),
    5: (("Upper", UPPER), ("Lower", LOWER), ("Push", PUSH), ("Pull", PULL), ("Legs", LEGS)),
    6: (("Push", PUSH), ("Pull", PULL), ("Legs", LEGS), ("Push", PUSH), ("Pull", PULL), ("Legs", LEGS)),
}
DEFAULT_WEEKDAYS = {2: (0, 3), 3: (0, 2, 4), 4: (0, 1, 3, 4), 5: (0, 1, 2, 4, 5), 6: (0, 1, 2, 3, 4, 5)}
HOME_EQUIPMENT = {"bodyweight", "dumbbell", "bands", "pullup_bar"}
GYM_EQUIPMENT = {"bodyweight", "barbell", "dumbbell", "bench", "rack", "pullup_bar", "cable", "machine",
                 "kettlebell", "bands", "dip_bars", "ez_bar"}
REST_S = {"compound": 150, "isolation": 75}


@dataclass
class Slot:
    exercise: Exercise
    compound: bool
    sets: int = 3


def _level_ok(exercise: Exercise, level: str) -> bool:
    return exercise.level not in LEVELS or LEVELS.index(exercise.level) <= LEVELS.index(level)


def _candidates(slot: str, exercises: list[Exercise], equipment: set[str], level: str) -> list[Exercise]:
    kind, value = slot.split(":", 1)
    if kind == "pattern":
        found = sorted((e for e in exercises if e.pattern == value), key=lambda e: not e.compound)
    else:
        found = [e for e in exercises if value in e.primary and not (e.compound and e.pattern in ("squat", "hinge"))]
        found.sort(key=lambda e: (e.compound, e.primary.index(value)))     # isolation first for a muscle slot
    return [e for e in found if available(e, equipment) and _level_ok(e, level)]


def _choose_days(days: int, exercises: list[Exercise], equipment: set[str], level: str) -> list[tuple[str, list[Slot]]]:
    used: dict[str, int] = {}
    plan = []
    for name, slots in SPLITS[days]:
        chosen: list[Slot] = []
        for slot in slots:
            options = [e for e in _candidates(slot, exercises, equipment, level)
                       if e.key not in {s.exercise.key for s in chosen}]
            if not options:
                continue
            turn = used.get(slot, 0)
            used[slot] = turn + 1
            exercise = options[turn % len(options)]
            chosen.append(Slot(exercise, exercise.compound))
        plan.append((name, chosen))
    return plan


def weekly_sets(plan: list[tuple[str, list[Slot]]]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for _, slots in plan:
        for slot in slots:
            for muscle in slot.exercise.primary:
                totals[muscle] = totals.get(muscle, 0.0) + slot.sets
            for muscle in slot.exercise.secondary:
                totals[muscle] = totals.get(muscle, 0.0) + 0.5 * slot.sets
    return {m: round(v, 1) for m, v in sorted(totals.items())}


def _balance(plan: list[tuple[str, list[Slot]]], target: int) -> None:
    """
    Scales each slot's sets toward the weekly target (2-5 sets per exercise) by the mean ratio target / current of
    its primary muscles, so a compound lift that trains several muscles balances them instead of following one.
    """
    for _ in range(5):
        totals = weekly_sets(plan)
        for _, slots in plan:
            for slot in slots:
                ratios = [target / totals[m] for m in slot.exercise.primary if totals.get(m)]
                if ratios:
                    slot.sets = max(2, min(5, round(slot.sets * sum(ratios) / len(ratios))))


def _week_parameters(week: int, weeks: int, periodisation: str, deload_every: int) -> dict:
    deload = deload_every > 0 and week % deload_every == 0 and week != 0
    phase = ""
    volume = 1.0
    rpe_shift = 0.0
    reps = ""
    if periodisation == "linear":
        loading = [w for w in range(1, weeks + 1) if not (deload_every and w % deload_every == 0)]
        position = loading.index(week) / max(len(loading) - 1, 1) if week in loading else 0.0
        rpe_shift = -1.0 + 1.5 * position                  # from base - 1 to base + 0.5
        phase = "linear progression"
    elif periodisation == "block":
        start = 1
        for name, share, factor, phase_reps, rpe in BLOCK_PHASES:
            length = max(1, round(weeks * share))
            if week < start + length or name == BLOCK_PHASES[-1][0]:
                phase, volume, reps, rpe_shift = name, factor, phase_reps, rpe
                break
            start += length
    else:
        phase = "daily undulating"
    if deload:
        phase = "deload"
    return {"deload": deload, "phase": phase, "volume": volume, "rpe_shift": rpe_shift, "reps": reps}


def _clip_rpe(value: float) -> float:
    return min(10.0, max(5.0, round(value * 2) / 2))


def generate(goal: str = "hypertrophy", level: str = "beginner", days: int = 3, equipment: set[str] | None = None,
             weeks: int = 8, periodisation: str = "", exercises: list[Exercise] | None = None,
             deload_every: int | None = None) -> dict:
    goal = str(goal or "hypertrophy").lower().replace(" ", "_")
    level = str(level or "beginner").lower()
    if goal not in GOALS:
        raise ValueError("goal must be one of " + ", ".join(GOALS))
    if level not in LEVELS:
        raise ValueError("level must be one of " + ", ".join(LEVELS))
    if int(days) not in SPLITS:
        raise ValueError("days per week must be 2-6")
    if not 1 <= int(weeks) <= 52:
        raise ValueError("weeks must be 1-52")
    days, weeks = int(days), int(weeks)
    periodisation = (periodisation or DEFAULT_PERIODISATION[level]).lower()
    if periodisation not in PERIODISATIONS:
        raise ValueError("periodisation must be one of " + ", ".join(PERIODISATIONS))
    equipment = set(equipment or GYM_EQUIPMENT) | {"bodyweight"}
    deload_every = DELOAD_EVERY[level] if deload_every is None else int(deload_every)
    if weeks < 3:
        deload_every = 0
    library = list(exercises or BUILTIN)
    base = _choose_days(days, library, equipment, level)
    target = WEEKLY_SETS[goal][level]
    _balance(base, target)
    compound_reps, compound_rpe, isolation_reps, isolation_rpe = INTENSITY[goal]
    plan_weeks = []
    for week in range(1, weeks + 1):
        params = _week_parameters(week, weeks, periodisation, deload_every)
        sessions = []
        for index, (name, slots) in enumerate(base):
            undulating = UNDULATING_DAYS[index % len(UNDULATING_DAYS)] if periodisation == "undulating" else None
            rows = []
            for slot in slots:
                if slot.compound:
                    reps, rpe = compound_reps, compound_rpe
                    if undulating:
                        reps, rpe = undulating[1], undulating[2]
                    elif periodisation == "block" and params["reps"]:
                        reps, rpe = params["reps"], params["rpe_shift"]
                else:
                    reps, rpe = isolation_reps, isolation_rpe
                if slot.exercise.pattern == "core":
                    reps = "10-15 or 30-60 s"
                if periodisation == "linear":
                    rpe += params["rpe_shift"]
                sets = max(1, round(slot.sets * params["volume"]))
                if params["deload"]:
                    sets, rpe = max(1, round(slot.sets * 0.6)), rpe - 2
                rpe = _clip_rpe(rpe)
                rows.append({"exercise": slot.exercise.name, "key": slot.exercise.key, "sets": sets, "reps": reps,
                             "rpe": rpe, "rir": round(10 - rpe, 1),
                             "rest_s": REST_S["compound" if slot.compound else "isolation"]})
            sessions.append({"day": index + 1, "name": name + (f" ({undulating[0]})" if undulating else ""),
                             "exercises": rows})
        plan_weeks.append({"week": week, "phase": params["phase"], "deload": params["deload"], "sessions": sessions})
    missing = [m for m in MAJOR_MUSCLES if m not in weekly_sets(base)]
    notes = ["RPE = rating of perceived exertion (10 = no repetition left); RIR = repetitions in reserve = 10 - RPE.",
             "Progression: when every set reaches the top of the rep range at the RPE given, add the smallest "
             "increment next session (double progression)."]
    if missing:
        notes.append("Muscles without direct work with this equipment: " + ", ".join(missing) + ".")
    return {"goal": goal, "level": level, "days_per_week": days, "weeks": weeks, "periodisation": periodisation,
            "deload_every": deload_every, "equipment": sorted(equipment), "weekly_sets_target": target,
            "weekly_sets": weekly_sets(base), "plan": plan_weeks, "notes": notes}


def markdown(programme: dict, full_weeks: int = 1) -> str:
    """The programme as text: the first weeks in full, then one line per week (phase, deload)."""
    lines = [f"Programme: {programme['goal']}, {programme['level']}, {programme['days_per_week']} days / week, "
             f"{programme['weeks']} weeks, {programme['periodisation']} periodisation"
             + (f", deload every {programme['deload_every']} weeks" if programme["deload_every"] else "")]
    lines.append("Weekly hard sets per muscle (primary 1, secondary 0.5), target "
                 f"{programme['weekly_sets_target']}: "
                 + ", ".join(f"{m} {v:g}" for m, v in programme["weekly_sets"].items()))
    for week in programme["plan"][:max(1, full_weeks)]:
        lines.append(f"\n## Week {week['week']} ({week['phase']})")
        for session in week["sessions"]:
            lines.append(f"### Day {session['day']}: {session['name']}")
            lines.append("| Exercise | Sets | Reps | RPE | RIR | Rest |")
            lines.append("|---|---|---|---|---|---|")
            for row in session["exercises"]:
                lines.append(f"| {row['exercise']} | {row['sets']} | {row['reps']} | {row['rpe']:g} | "
                             f"{row['rir']:g} | {row['rest_s']} s |")
    if len(programme["plan"]) > full_weeks:
        lines.append("\n## Following weeks")
        for week in programme["plan"][full_weeks:]:
            first = week["sessions"][0]["exercises"][0] if week["sessions"] and week["sessions"][0]["exercises"] else None
            detail = f"{first['exercise']} {first['sets']}x{first['reps']} @ RPE {first['rpe']:g}" if first else ""
            lines.append(f"- Week {week['week']}: {week['phase']}" + (f" (e.g. {detail})" if detail else ""))
    lines += [f"\n- {note}" for note in programme["notes"]]
    return "\n".join(lines)


def write_excel(programme: dict, target: Path) -> Path:
    from openpyxl import Workbook
    from openpyxl.styles import Font

    book = Workbook()
    summary = book.active
    summary.title = "Summary"
    for row in (("Goal", programme["goal"]), ("Level", programme["level"]),
                ("Days per week", programme["days_per_week"]), ("Weeks", programme["weeks"]),
                ("Periodisation", programme["periodisation"]), ("Deload every", programme["deload_every"]),
                ("Weekly sets target", programme["weekly_sets_target"])):
        summary.append(row)
    summary.append(())
    summary.append(("Muscle", "Weekly sets"))
    for muscle, value in programme["weekly_sets"].items():
        summary.append((muscle, value))
    for week in programme["plan"]:
        sheet = book.create_sheet(f"Week {week['week']}")
        sheet.append((f"Week {week['week']}", week["phase"]))
        sheet["A1"].font = Font(bold=True)
        for session in week["sessions"]:
            sheet.append(())
            sheet.append((f"Day {session['day']}", session["name"]))
            sheet.append(("Exercise", "Sets", "Reps", "RPE", "RIR", "Rest (s)", "Load used", "Notes"))
            for row in session["exercises"]:
                sheet.append((row["exercise"], row["sets"], row["reps"], row["rpe"], row["rir"], row["rest_s"]))
        sheet.column_dimensions["A"].width = 38
    book.save(target)
    return target


def _ics_text(value: str) -> str:
    return value.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


def _fold(line: str) -> str:
    """RFC 5545: lines longer than 75 octets are folded with CRLF + space."""
    data = line.encode("utf-8")
    if len(data) <= 75:
        return line
    parts, current = [], b""
    for char in line:
        encoded = char.encode("utf-8")
        if len(current) + len(encoded) > (75 if not parts else 74):
            parts.append(current.decode("utf-8"))
            current = b""
        current += encoded
    parts.append(current.decode("utf-8"))
    return "\r\n ".join(parts)


def ics_calendar(programme: dict, start: date, weekdays: tuple[int, ...] | None = None, hour: int = 18,
                 minutes: int = 60) -> str:
    """One event per session on the weekdays (0 = Monday) from the first Monday on or after `start`; floating times."""
    days = programme["days_per_week"]
    weekdays = tuple(weekdays or DEFAULT_WEEKDAYS[days])
    if len(weekdays) != days or any(not 0 <= d <= 6 for d in weekdays):
        raise ValueError(f"give {days} weekdays (0 = Monday ... 6 = Sunday)")
    monday = start + timedelta(days=(7 - start.weekday()) % 7)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//CarlEgid//Fitness programme//EN", "CALSCALE:GREGORIAN"]
    for week in programme["plan"]:
        for session, weekday in zip(week["sessions"], sorted(weekdays)):
            day = monday + timedelta(weeks=week["week"] - 1, days=weekday)
            begin = datetime(day.year, day.month, day.day, hour, 0)
            end = begin + timedelta(minutes=minutes)
            description = "\n".join(f"{r['exercise']}: {r['sets']} x {r['reps']} @ RPE {r['rpe']:g} (RIR {r['rir']:g})"
                                    for r in session["exercises"])
            lines += ["BEGIN:VEVENT", f"UID:{uuid.uuid4()}@carlegid", f"DTSTAMP:{stamp}",
                      f"DTSTART:{begin:%Y%m%dT%H%M%S}", f"DTEND:{end:%Y%m%dT%H%M%S}",
                      _fold("SUMMARY:" + _ics_text(f"W{week['week']} {session['name']}"
                                                   + (" - deload" if week["deload"] else ""))),
                      _fold("DESCRIPTION:" + _ics_text(description)), "END:VEVENT"]
    lines.append("END:VCALENDAR")
    return "\r\n".join(lines) + "\r\n"
