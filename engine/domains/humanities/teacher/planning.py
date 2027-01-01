"""
Lesson timing, study calendars, rubrics and focus sessions: the numbers and dates the teacher agent uses, computed.

- lesson_plan: a timed lesson skeleton for a didactic model (5E, Gagné's nine events, gradual release "I do / we do /
  you do", a popular-science talk), cut into attention blocks with retrieval checks and breaks; the minutes always add
  up to the requested total. The block length per audience is a rule of thumb, stated as such.
- study_schedule: from today to the exam: first study of each topic, expanding reviews (1, 3, 7, 14, 30 days),
  interleaved mixed reviews and a final practice test, within the minutes per day; .ics export.
- rubric / rubric_score: an analytic rubric (criteria x levels) and the weighted score of a performance.
- focus_plan: Pomodoro intervals for a study session.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

AUDIENCES = ("child", "preteen", "teen", "university", "adult", "professional")
# Minutes of continuous explanation before a change of activity: a rule of thumb from classroom practice, not a law
ATTENTION_BLOCK = {"child": 10, "preteen": 12, "teen": 15, "university": 15, "adult": 15, "professional": 15}
MODELS = ("5e", "gagne", "gradual_release", "talk")

# (phase, share of the time, what happens, technique)
PHASES = {
    "5e": (
        ("Engage", 10, "hook: a puzzle, a surprising fact, a short story or a demonstration that opens a question",
         "curiosity gap"),
        ("Explore", 20, "learners try, predict or investigate before being told", "productive struggle"),
        ("Explain", 30, "the idea in small steps, a worked example, a diagram next to the words",
         "worked example + dual coding"),
        ("Elaborate", 25, "apply it to a new case; mix it with earlier topics", "transfer + interleaving"),
        ("Evaluate", 15, "retrieval questions without notes, then feedback; exit ticket", "retrieval practice"),
    ),
    "gagne": (
        ("Gain attention", 5, "a question, image or story linked to the learners' world", "hook"),
        ("State the objectives", 5, "what they will be able to do at the end (observable verbs)", "advance organiser"),
        ("Recall prior knowledge", 10, "2-3 quick questions on what they already know", "activation"),
        ("Present the content", 25, "small chunks, concrete then abstract, example after each idea", "chunking"),
        ("Guide the learning", 15, "worked examples that fade into partial ones", "fading"),
        ("Practice", 20, "learners do it themselves", "retrieval practice"),
        ("Feedback", 5, "specific: what was right, what to change, how", "formative feedback"),
        ("Assess", 10, "short check without notes", "testing effect"),
        ("Retention and transfer", 5, "link to real life and schedule the first review", "spacing"),
    ),
    "gradual_release": (
        ("Hook", 10, "why this matters, a problem to solve", "relevance"),
        ("I do", 25, "the teacher models the whole process thinking aloud", "modelling"),
        ("We do", 25, "solved together, the learners take over step by step", "scaffolding"),
        ("You do", 30, "independent practice, help only on request", "deliberate practice"),
        ("Recap", 10, "learners summarise in their own words; exit ticket", "self-explanation"),
    ),
    "talk": (
        ("Hook", 10, "open with a story, a mystery or a striking number", "curiosity gap"),
        ("The question", 10, "the one question the talk answers", "single key message"),
        ("The journey", 55, "three acts: the problem, the attempts and failures, the discovery", "storytelling"),
        ("The key idea", 10, "the message in one sentence, one analogy and where the analogy stops working",
         "analogy"),
        ("Takeaways and questions", 15, "three things to remember, then questions", "recap"),
    ),
}

BLOOM = {
    "remember": (("elencare", "definire", "riconoscere", "ricordare"), ("list", "define", "recognise", "recall")),
    "understand": (("spiegare", "riassumere", "classificare", "confrontare"),
                   ("explain", "summarise", "classify", "compare")),
    "apply": (("applicare", "calcolare", "risolvere", "usare"), ("apply", "calculate", "solve", "use")),
    "analyze": (("analizzare", "distinguere", "organizzare", "collegare"),
                ("analyse", "distinguish", "organise", "relate")),
    "evaluate": (("valutare", "giustificare", "criticare", "argomentare"),
                 ("evaluate", "justify", "critique", "argue")),
    "create": (("progettare", "costruire", "formulare", "inventare"), ("design", "build", "formulate", "invent")),
}
BLOOM_RANGE = {"child": ("remember", "understand", "apply"), "preteen": ("remember", "understand", "apply"),
               "teen": ("understand", "apply", "analyze"), "university": ("apply", "analyze", "evaluate"),
               "adult": ("understand", "apply", "evaluate"), "professional": ("apply", "evaluate", "create")}


@dataclass
class Segment:
    start: int
    minutes: int
    phase: str
    activity: str
    technique: str

    def to_dict(self) -> dict:
        return {"start_min": self.start, "end_min": self.start + self.minutes, "minutes": self.minutes,
                "phase": self.phase, "activity": self.activity, "technique": self.technique}


def _shares(total: int, weights: list[int]) -> list[int]:
    """Whole minutes proportional to the weights, adding up exactly to total (largest remainder)."""
    raw = [total * w / sum(weights) for w in weights]
    whole = [int(x) for x in raw]
    order = sorted(range(len(raw)), key=lambda i: raw[i] - whole[i], reverse=True)
    for i in order[:total - sum(whole)]:
        whole[i] += 1
    return whole


def lesson_plan(minutes: int, audience: str = "adult", model: str = "5e", breaks: bool | None = None) -> dict:
    minutes = int(minutes)
    if not 5 <= minutes <= 480:
        raise ValueError("a lesson lasts 5-480 minutes")
    if audience not in AUDIENCES:
        raise ValueError(f"audience must be one of {', '.join(AUDIENCES)}")
    if model not in MODELS:
        raise ValueError(f"model must be one of {', '.join(MODELS)}")
    block = ATTENTION_BLOCK[audience]
    with_breaks = (minutes > 60 and model != "talk") if breaks is None else bool(breaks)
    break_every, break_len = (50, 10) if audience in ("university", "adult", "professional") else (45, 10)
    n_breaks = (minutes - 1) // (break_every + break_len) if with_breaks else 0
    teaching = minutes - n_breaks * break_len
    phases = PHASES[model]
    shares = _shares(teaching, [share for _name, share, _what, _tech in phases])
    # Phases too short for this lesson are merged into the next one (a 10-minute lesson has no 1-minute phase)
    merged: list[list] = []
    for (name, _share, what, tech), length in zip(phases, shares):
        if merged and merged[-1][1] < 2:
            merged[-1][1] += length
            merged[-1][0] += f" + {name}"
            continue
        merged.append([name, length, what, tech])
    if len(merged) > 1 and merged[-1][1] < 2:
        last = merged.pop()
        merged[-1][1] += last[1]
    segments: list[Segment] = []
    for name, length, what, tech in merged:
        # a phase longer than one attention block is cut into equal parts with a 2-minute retrieval check between
        parts = max(1, -(-length // block))
        while parts > 1 and (length - 2 * (parts - 1)) / parts < 4:
            parts -= 1
        body = length - 2 * (parts - 1)
        sizes = [body // parts + (1 if i < body % parts else 0) for i in range(parts)]
        for i, size in enumerate(sizes):
            segments.append(Segment(0, size, name if parts == 1 else f"{name} ({i + 1}/{parts})", what, tech))
            if i < parts - 1:
                segments.append(Segment(0, 2, "Retrieval check",
                                        "one question everybody answers (no notes), then the right answer", "testing"))
    # breaks go on the segment boundary nearest to each evenly spaced target, never first or last
    for k in range(1, n_breaks + 1):
        target = k * teaching / (n_breaks + 1)
        clock, best, best_gap = 0, None, None
        for index, segment in enumerate(segments[:-1]):
            clock += segment.minutes if segment.phase != "Break" else 0
            nxt = segments[index + 1]
            if segment.phase == "Break" or nxt.phase == "Break":
                continue
            gap = abs(clock - target)
            if best_gap is None or gap < best_gap:
                best, best_gap = index + 1, gap
        if best is not None:
            segments.insert(best, Segment(0, break_len, "Break", "real break: stand up, move, no screens", "rest"))
    clock = 0
    for segment in segments:
        segment.start = clock
        clock += segment.minutes
    assert clock == minutes, (clock, minutes)
    levels = BLOOM_RANGE[audience]
    return {
        "minutes": minutes, "audience": audience, "model": model,
        "attention_block_min": block,
        "attention_note": "block length = rule of thumb from classroom practice (not a fixed law): change activity "
                          "or ask a question when attention drops, earlier for younger learners",
        "segments": [s.to_dict() for s in segments],
        "objective_levels": list(levels),
        "objective_verbs": {level: {"it": list(BLOOM[level][0]), "en": list(BLOOM[level][1])} for level in levels},
    }


def lesson_markdown(plan: dict, topic: str = "") -> str:
    head = f"### Lesson plan{': ' + topic if topic else ''} ({plan['minutes']} min, {plan['audience']}, " \
           f"{plan['model']})\n\n| time | min | phase | what happens | technique |\n|---|---|---|---|---|\n"
    rows = [f"| {s['start_min']}-{s['end_min']} | {s['minutes']} | {s['phase']} | {s['activity']} | "
            f"{s['technique']} |" for s in plan["segments"]]
    verbs = "; ".join(f"{level}: {', '.join(v['en'])}" for level, v in plan["objective_verbs"].items())
    return head + "\n".join(rows) + f"\n\nObjective verbs (Bloom): {verbs}\n\n_{plan['attention_note']}_"


# --------------------------------------------------------------------------- #
# Study calendar
# --------------------------------------------------------------------------- #

WEEKDAYS = {"mon": 0, "tue": 1, "wed": 2, "thu": 3, "fri": 4, "sat": 5, "sun": 6,
            "lun": 0, "mar": 1, "mer": 2, "gio": 3, "ven": 4, "sab": 5, "dom": 6}
REVIEW_OFFSETS = (1, 3, 7, 14, 30)


@dataclass
class Day:
    day: date
    capacity: int
    tasks: list[dict] = field(default_factory=list)

    @property
    def used(self) -> int:
        return sum(task["minutes"] for task in self.tasks)

    def free(self) -> int:
        return self.capacity - self.used


def _weekday(name: str) -> int:
    key = str(name).strip().lower()[:3]
    if key not in WEEKDAYS:
        raise ValueError(f"unknown weekday {name!r}")
    return WEEKDAYS[key]


def study_schedule(topics: list, exam: str, start: str = "", minutes_per_day: int = 90, rest_days=(),
                   review_minutes: int = 15, final_days: int = 2) -> dict:
    exam_day = datetime.fromisoformat(str(exam)).date()
    first = datetime.fromisoformat(str(start)).date() if start else date.today()
    if exam_day <= first:
        raise ValueError("the exam must be after the start day")
    if not topics:
        raise ValueError("give at least one topic")
    minutes_per_day = int(minutes_per_day)
    if not 15 <= minutes_per_day <= 720:
        raise ValueError("minutes_per_day must be 15-720")
    rest = {_weekday(name) for name in rest_days or ()}
    days = [Day(first + timedelta(n), minutes_per_day) for n in range((exam_day - first).days)
            if (first + timedelta(n)).weekday() not in rest]
    if not days:
        raise ValueError("no study day left before the exam")
    items = []
    for raw in topics:
        topic = {"name": raw} if isinstance(raw, str) else dict(raw)
        name = str(topic.get("name") or "").strip()
        if not name:
            raise ValueError("every topic needs a name")
        weight = min(3, max(1, int(topic.get("weight", 1))))
        difficulty = min(3, max(1, int(topic.get("difficulty", 2))))
        items.append({"name": name, "sessions": max(1, math.ceil(weight * difficulty / 2)),
                      "session_minutes": int(topic.get("minutes") or min(50, max(25, minutes_per_day // 2)))})
    warnings = []
    final = min(max(0, int(final_days)), max(0, len(days) - 1))
    final_slots = days[len(days) - final:] if final else []
    learn_days = days[:len(days) - final] if final else days
    # first study: in order, spread over the first ~70 % of the learning days so the reviews fit before the exam
    window = learn_days[:max(1, int(len(learn_days) * 0.7))]
    queue = [(item, n) for item in items for n in range(item["sessions"])]
    cursor = 0
    for item, n in queue:
        placed = False
        for index in range(cursor, len(learn_days)):
            day = learn_days[index]
            if day.free() >= item["session_minutes"] or (not day.tasks and day.capacity >= 15):
                minutes = min(item["session_minutes"], day.free())
                day.tasks.append({"kind": "study", "topic": item["name"], "minutes": minutes,
                                  "part": f"{n + 1}/{item['sessions']}"})
                item["last_study"] = day.day
                cursor = index if day.free() >= 15 else index + 1
                placed = True
                if index >= len(window):
                    warnings.append(f"{item['name']}: first study late, few reviews fit before the exam")
                break
        if not placed:
            warnings.append(f"{item['name']} part {n + 1}: no room left; add minutes per day or start earlier")
    # expanding reviews after the last study session of each topic
    for item in items:
        anchor = item.get("last_study")
        if anchor is None:
            continue
        for offset in REVIEW_OFFSETS:
            target = anchor + timedelta(offset)
            candidates = [d for d in learn_days if d.day >= target and d.free() >= review_minutes]
            if not candidates or candidates[0].day >= (final_slots[0].day if final_slots else exam_day):
                break
            day = candidates[0]
            if (day.day - target).days > max(1, offset // 2):
                continue                                  # too far from the planned spacing: skip this review
            day.tasks.append({"kind": "review", "topic": item["name"], "minutes": review_minutes,
                              "method": "retrieval: write or say what you remember, then check; flashcards due"})
    names = [item["name"] for item in items]
    for n, day in enumerate(final_slots):
        if n == len(final_slots) - 1:
            day.tasks.append({"kind": "practice_test", "topic": "all", "minutes": day.capacity,
                              "method": "timed mock exam without notes, then correct it and review only the errors"})
        else:
            day.tasks.append({"kind": "mixed_review", "topic": ", ".join(names), "minutes": day.capacity,
                              "method": "interleaved: alternate topics and problem types"})
    plan = [{"date": d.day.isoformat(), "weekday": d.day.strftime("%a"), "minutes": d.used, "tasks": d.tasks}
            for d in days if d.tasks]
    reviews = sum(1 for d in days for t in d.tasks if t["kind"] == "review")
    return {"start": first.isoformat(), "exam": exam_day.isoformat(), "study_days": len(days),
            "minutes_per_day": minutes_per_day, "reviews": reviews, "days": plan, "warnings": sorted(set(warnings)),
            "method": "spacing (expanding reviews 1-3-7-14-30 days), retrieval practice, interleaving in the last "
                      "days, a full practice test before the exam"}


def schedule_ics(schedule: dict, start_time: str = "18:00", title: str = "Study") -> str:
    hour, minute = (int(part) for part in str(start_time or "18:00").split(":")[:2])
    stamp = datetime.utcnow().strftime("%Y%m%dT%H%M%SZ")
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//CarlEgid//teacher//EN", "CALSCALE:GREGORIAN"]
    for n, day in enumerate(schedule["days"]):
        begin = datetime.fromisoformat(day["date"]).replace(hour=hour, minute=minute)
        end = begin + timedelta(minutes=max(15, day["minutes"]))
        summary = f"{title}: " + "; ".join(f"{t['kind'].replace('_', ' ')} {t['topic']}" for t in day["tasks"])
        description = "\\n".join(f"{t['minutes']} min {t['kind']} - {t['topic']}" for t in day["tasks"])
        lines += ["BEGIN:VEVENT", f"UID:carlegid-study-{schedule['exam']}-{n}@local", f"DTSTAMP:{stamp}",
                  f"DTSTART:{begin:%Y%m%dT%H%M%S}", f"DTEND:{end:%Y%m%dT%H%M%S}",
                  "SUMMARY:" + _ics_text(summary[:200]), "DESCRIPTION:" + _ics_text(description), "END:VEVENT"]
    lines.append("END:VCALENDAR")
    return "\r\n".join(lines) + "\r\n"


def _ics_text(text: str) -> str:
    return text.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


# --------------------------------------------------------------------------- #
# Rubrics
# --------------------------------------------------------------------------- #

SCALES = {
    "it_competenze": ("Iniziale", "Base", "Intermedio", "Avanzato"),
    "four": ("Beginning", "Developing", "Proficient", "Exemplary"),
    "five": ("1", "2", "3", "4", "5"),
}


def rubric(criteria: list, scale: str = "four", levels: list | None = None) -> dict:
    names = list(levels) if levels else list(SCALES.get(scale) or ())
    if len(names) < 2:
        raise ValueError(f"scale must be one of {', '.join(SCALES)} or give at least 2 levels")
    rows = []
    for raw in criteria or ():
        item = {"name": raw} if isinstance(raw, str) else dict(raw)
        if not str(item.get("name") or "").strip():
            raise ValueError("every criterion needs a name")
        descriptors = list(item.get("descriptors") or [])
        rows.append({"name": item["name"], "weight": float(item.get("weight", 1)),
                     "descriptors": descriptors + [""] * (len(names) - len(descriptors))})
    if not rows:
        raise ValueError("give at least one criterion")
    total = sum(row["weight"] for row in rows)
    for row in rows:
        row["weight_percent"] = round(100 * row["weight"] / total, 1)
    return {"levels": names, "points": list(range(1, len(names) + 1)), "criteria": rows}


def rubric_markdown(data: dict) -> str:
    head = "| criterion | weight | " + " | ".join(f"{n} ({p})" for n, p in zip(data["levels"], data["points"]))
    sep = "|---|---|" + "---|" * len(data["levels"])
    rows = [f"| {r['name']} | {r['weight_percent']} % | " + " | ".join(d or "…" for d in r["descriptors"]) + " |"
            for r in data["criteria"]]
    return "\n".join([head + " |", sep] + rows)


def rubric_score(data: dict, scores: dict, grade_min: float = 1, grade_max: float = 10) -> dict:
    """Weighted score of a performance: `scores` = criterion -> level name or level number (1 = lowest)."""
    levels = data["levels"]
    top = len(levels)
    total_weight = sum(row["weight"] for row in data["criteria"])
    detail, weighted = [], 0.0
    for row in data["criteria"]:
        if row["name"] not in scores:
            raise ValueError(f"no level given for {row['name']!r}")
        value = scores[row["name"]]
        point = levels.index(value) + 1 if value in levels else int(value)
        if not 1 <= point <= top:
            raise ValueError(f"{row['name']}: level must be 1-{top} or one of {', '.join(levels)}")
        weighted += row["weight"] * point
        detail.append({"criterion": row["name"], "level": levels[point - 1], "points": point})
    mean = weighted / total_weight
    fraction = (mean - 1) / (top - 1)
    return {"criteria": detail, "weighted_mean_level": round(mean, 2), "percent": round(100 * fraction, 1),
            "grade": round(grade_min + fraction * (grade_max - grade_min), 1), "grade_scale": [grade_min, grade_max],
            "note": "linear conversion from the lowest level (= min grade) to the highest (= max grade)"}


# --------------------------------------------------------------------------- #
# Focus sessions
# --------------------------------------------------------------------------- #

def focus_plan(minutes: int, focus: int = 25, short_break: int = 5, long_break: int = 15, long_every: int = 4) -> dict:
    minutes, focus = int(minutes), int(focus)
    if not 10 <= minutes <= 600 or not 5 <= focus <= 90:
        raise ValueError("a session lasts 10-600 minutes, a focus block 5-90")
    intervals, clock, blocks = [], 0, 0
    while clock < minutes:
        length = min(focus, minutes - clock)
        if length < 5 and intervals:
            intervals[-1]["minutes"] += length
            clock += length
            break
        blocks += 1
        intervals.append({"kind": "focus", "start_min": clock, "minutes": length, "block": blocks})
        clock += length
        if clock >= minutes:
            break
        pause = long_break if blocks % long_every == 0 else short_break
        pause = min(pause, minutes - clock)
        intervals.append({"kind": "long_break" if pause == long_break else "break", "start_min": clock,
                          "minutes": pause})
        clock += pause
    return {"minutes": minutes, "focus_blocks": blocks, "intervals": intervals,
            "tips": ["one task per block, written down before it starts",
                     "phone in another room; notifications off",
                     "at each break: stand up, look far away, water; no social media",
                     "end of block: 1 minute writing what you remember (retrieval)"]}
