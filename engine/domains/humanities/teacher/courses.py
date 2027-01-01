"""
Whole courses toward a goal: the model proposes the lessons (titles, objectives, prerequisites); the code checks and
schedules them.

- prerequisites resolved by id or title, cycles refused, lessons put in a valid order (the given order wherever the
  prerequisites allow it);
- every objective's Bloom level read from its verb (planning.BLOOM): the course must climb from remembering to applying
  and beyond; lessons with no observable verb are flagged;
- checkpoints: a cumulative quiz at the end of every module, spaced reviews of each module 7 and 21 days later, a
  final project or exam when the course has none;
- calendar: sessions on the chosen weekdays from the start date, each with the minutes per session, lessons never
  split; .ics export;
- progress: lessons done with their scores, percent, next lesson, behind schedule, scores under the mastery threshold
  (a remedial review is proposed).
"""

from __future__ import annotations

import hashlib
import re
from datetime import date, datetime, timedelta

from engine.domains.humanities.teacher.planning import BLOOM, WEEKDAYS, _ics_text

KINDS = ("lesson", "practice", "project", "review", "assessment")
LEVEL_ORDER = ("remember", "understand", "apply", "analyze", "evaluate", "create")
MASTERY = 70
# the labels the code adds to a course, in the course's language (Italian courses had English ones) (review 2026-10-29)
LABELS = {
    "en": {"module": "Module 1", "checkpoint": "Checkpoint: {module}", "project": "Final project",
           "exam": "Final exam", "retrieve": "retrieve the key ideas of the module without notes",
           "check_notes": "cumulative quiz (teach_quiz) + flashcards of the module (teach_cards); score under "
                          "{mastery} % = remedial review before going on",
           "apply": "apply the whole course to a real task of your own",
           "show": "show the course goal under exam conditions", "rubric": "assessed with a rubric (teach_plan rubric)"},
    "it": {"module": "Modulo 1", "checkpoint": "Verifica: {module}", "project": "Progetto finale",
           "exam": "Esame finale", "retrieve": "richiamare le idee chiave del modulo senza appunti",
           "check_notes": "quiz cumulativo (teach_quiz) + flashcard del modulo (teach_cards); punteggio sotto il "
                          "{mastery} % = ripasso di recupero prima di proseguire",
           "apply": "applicare l'intero corso a un compito reale proprio",
           "show": "dimostrare l'obiettivo del corso in condizioni d'esame",
           "rubric": "valutato con una rubrica (teach_plan rubric)"},
}
# more observable verbs (IT / EN) on top of planning.BLOOM's short lists
EXTRA_VERBS = {
    "remember": ("richiamare", "memorizzare", "nominare", "retrieve", "name", "memorise", "memorize", "identify",
                 "identificare"),
    "understand": ("descrivere", "interpretare", "illustrare", "describe", "interpret", "illustrate", "paraphrase"),
    "apply": ("scrivere", "programmare", "eseguire", "dimostrare", "write", "code", "execute", "demonstrate",
              "implement", "implementare", "prevedere", "predict", "convert", "convertire"),
    "analyze": ("analyze", "summarize", "organize", "scomporre", "break down", "debug", "testare", "test"),
    "evaluate": ("verificare", "verify", "check", "decide", "decidere", "assess", "argue"),
    "create": ("creare", "create", "compose", "comporre", "plan", "pianificare", "produce", "produrre"),
}


def _verb_level(text: str) -> str | None:
    words = re.findall(r"[^\W\d_]+", str(text).lower())
    found = None
    for level in LEVEL_ORDER:
        verbs = set(BLOOM[level][0]) | set(BLOOM[level][1]) | set(EXTRA_VERBS[level])
        if any(w in verbs or any(len(v) > 5 and w.startswith(v[:-1]) for v in verbs) for w in words[:3]):
            found = level
    return found


def build(title: str, goal: str, lessons: list, start: str = "", weekdays=("mon", "wed", "fri"),
          minutes_per_session: int = 60, level: str = "", final_kind: str = "project", language: str = "") -> dict:
    text = LABELS.get(str(language or "en").lower()[:2], LABELS["en"])
    if not lessons:
        raise ValueError("give the lessons (title, module, objectives, minutes, prerequisites)")
    items = []
    for n, raw in enumerate(lessons, 1):
        item = {"title": raw} if isinstance(raw, str) else dict(raw)
        if not str(item.get("title") or "").strip():
            raise ValueError(f"lesson {n} has no title")
        kind = str(item.get("kind") or "lesson").lower()
        if kind not in KINDS:
            raise ValueError(f"lesson {n}: kind must be one of {', '.join(KINDS)}")
        items.append({"id": str(item.get("id") or n), "title": item["title"].strip(),
                      "module": str(item.get("module") or text["module"]).strip(), "kind": kind,
                      "objectives": [str(o) for o in item.get("objectives") or []],
                      "minutes": max(10, min(480, int(item.get("minutes") or minutes_per_session))),
                      "prerequisites": [str(p) for p in item.get("prerequisites") or []],
                      "notes": str(item.get("notes") or ""), "materials": list(item.get("materials") or [])})
    ids = [i["id"] for i in items]
    if len(set(ids)) != len(ids):
        raise ValueError("two lessons have the same id")
    by_title = {i["title"].lower(): i["id"] for i in items}
    for item in items:
        resolved = []
        for prerequisite in item["prerequisites"]:
            key = prerequisite if prerequisite in ids else by_title.get(prerequisite.lower())
            if key is None:
                raise ValueError(f"{item['title']}: unknown prerequisite {prerequisite!r}")
            if key == item["id"]:
                raise ValueError(f"{item['title']} cannot be its own prerequisite")
            resolved.append(key)
        item["prerequisites"] = resolved
    ordered = _order(items)
    warnings = []
    moved = [i["title"] for i, j in zip(ordered, items) if i["id"] != j["id"]]
    if moved:
        warnings.append("order changed so that every prerequisite comes first: " + ", ".join(moved[:6]))
    # modules in the order of their first lesson, then checkpoints and the final work
    modules: list[dict] = []
    for item in ordered:
        if not modules or modules[-1]["title"] != item["module"]:
            if any(m["title"] == item["module"] for m in modules):
                warnings.append(f"module {item['module']!r} is split by prerequisites of another module")
            modules.append({"title": item["module"], "lessons": []})
        modules[-1]["lessons"].append(item)
    counter = 0
    for module in modules:
        if not any(l["kind"] in ("assessment", "review") for l in module["lessons"]) and len(module["lessons"]) > 1:
            counter += 1
            module["lessons"].append({"id": f"check{counter}",
                                      "title": text["checkpoint"].format(module=module["title"]),
                                      "module": module["title"], "kind": "assessment", "minutes": 30,
                                      "objectives": [text["retrieve"]],
                                      "prerequisites": [l["id"] for l in module["lessons"]],
                                      "notes": text["check_notes"].format(mastery=MASTERY),
                                      "materials": [], "auto": True})
    if not any(l["kind"] in ("project", "assessment") and not l.get("auto") for m in modules for l in m["lessons"]):
        modules[-1]["lessons"].append({"id": "final", "title": text["project"] if final_kind == "project"
                                       else text["exam"], "module": modules[-1]["title"],
                                       "kind": "project" if final_kind == "project" else "assessment",
                                       "minutes": max(60, minutes_per_session), "prerequisites": [],
                                       "objectives": [text["apply"] if final_kind == "project" else text["show"]],
                                       "notes": text["rubric"], "materials": [],
                                       "auto": True})
    levels = []
    for module in modules:
        for lesson in module["lessons"]:
            found = [_verb_level(o) for o in lesson["objectives"]]
            lesson["bloom"] = max((l for l in found if l), key=LEVEL_ORDER.index, default=None)
            if lesson["objectives"] and not any(found):
                warnings.append(f"{lesson['title']}: objectives without an observable verb "
                                "(explain, solve, compare, design…)")
            if not lesson["objectives"] and lesson["kind"] == "lesson":
                warnings.append(f"{lesson['title']}: no objectives")
            if lesson["bloom"] and not lesson.get("auto"):
                levels.append(LEVEL_ORDER.index(lesson["bloom"]))
    if levels and max(levels) < LEVEL_ORDER.index("apply"):
        warnings.append("the course never goes beyond remembering / understanding: add practice and application")
    course = {"title": title or "Course", "goal": goal or "", "level": level, "modules": modules,
              "minutes_per_session": int(minutes_per_session), "weekdays": list(weekdays),
              "created": datetime.now().isoformat()[:19], "warnings": warnings}
    schedule(course, start)
    return course


def _order(items: list[dict]) -> list[dict]:
    """Topological order keeping the given order where possible (Kahn with a stable queue); cycles refused."""
    position = {item["id"]: n for n, item in enumerate(items)}
    waiting = {item["id"]: set(item["prerequisites"]) for item in items}
    done, result = set(), []
    while len(result) < len(items):
        ready = [i for i in items if i["id"] not in done and waiting[i["id"]] <= done]
        if not ready:
            cycle = [i["title"] for i in items if i["id"] not in done]
            raise ValueError("the prerequisites form a cycle among: " + ", ".join(cycle[:8]))
        pick = min(ready, key=lambda i: position[i["id"]])
        result.append(pick)
        done.add(pick["id"])
    return result


def lessons(course: dict) -> list[dict]:
    return [lesson for module in course["modules"] for lesson in module["lessons"]]


def schedule(course: dict, start: str = "") -> dict:
    days = sorted({WEEKDAYS[str(d).strip().lower()[:3]] for d in course.get("weekdays") or ("mon",)})
    capacity = int(course.get("minutes_per_session") or 60)
    day = datetime.fromisoformat(start).date() if start else date.today()
    while day.weekday() not in days:
        day += timedelta(1)
    free = capacity
    for lesson in lessons(course):
        if lesson["minutes"] > free and free < capacity:
            day = _next_day(day, days)
            free = capacity
        lesson["date"] = day.isoformat()
        free -= lesson["minutes"]
        if lesson["minutes"] > capacity:
            course["warnings"].append(f"{lesson['title']} ({lesson['minutes']} min) is longer than a session")
        if free <= 0:
            day = _next_day(day, days)
            free = capacity
    # spaced reviews of each module, 7 and 21 days after its last lesson
    reviews = []
    for module in course["modules"]:
        last = max(datetime.fromisoformat(l["date"]).date() for l in module["lessons"])
        for offset in (7, 21):
            reviews.append({"module": module["title"], "date": (last + timedelta(offset)).isoformat(),
                            "minutes": 15, "what": "retrieval review: flashcards due + 3 questions from memory"})
    all_dates = [l["date"] for l in lessons(course)]
    course.update(start=all_dates[0], end=max(all_dates), sessions=len(set(all_dates)), reviews=reviews,
                  total_minutes=sum(l["minutes"] for l in lessons(course)))
    course["weeks"] = (datetime.fromisoformat(course["end"]).date() -
                       datetime.fromisoformat(course["start"]).date()).days // 7 + 1
    return course


def _next_day(day: date, weekdays: list[int]) -> date:
    day += timedelta(1)
    while day.weekday() not in weekdays:
        day += timedelta(1)
    return day


def find(course: dict, key: str) -> dict:
    for lesson in lessons(course):
        if lesson["id"] == str(key) or lesson["title"].lower() == str(key).lower():
            return lesson
    raise ValueError(f"no lesson {key!r} in this course")


def mark_done(course: dict, key: str, score: float | None = None, on: str = "") -> dict:
    lesson = find(course, key)
    lesson["done"] = on or date.today().isoformat()
    if score is not None:
        lesson["score"] = max(0.0, min(100.0, float(score)))
    return lesson


def progress(course: dict, today: date | None = None) -> dict:
    today = today or date.today()
    items = lessons(course)
    done = [l for l in items if l.get("done")]
    behind = [l["title"] for l in items if not l.get("done") and datetime.fromisoformat(l["date"]).date() < today]
    weak = [{"lesson": l["title"], "score": l["score"]} for l in done if l.get("score") is not None
            and l["score"] < MASTERY]
    pending = [l for l in items if not l.get("done")]
    ready = [l for l in pending if all(any(d["id"] == p for d in done) for p in l.get("prerequisites", []))]
    scores = [l["score"] for l in done if l.get("score") is not None]
    reviews_due = [r for r in course.get("reviews", []) if datetime.fromisoformat(r["date"]).date() <= today
                   and not r.get("done")]
    return {"title": course["title"], "done": len(done), "total": len(items),
            "percent": round(100 * len(done) / len(items), 1), "next": (ready or pending or [{}])[0].get("title"),
            "behind_schedule": behind, "mean_score": round(sum(scores) / len(scores), 1) if scores else None,
            "below_mastery": weak, "reviews_due": reviews_due,
            "advice": "remedial review of the lessons below mastery before new material" if weak else ""}


def add_material(course: dict, key: str, material: dict) -> dict:
    lesson = find(course, key)
    url = str(material.get("url") or "").strip()
    if not url.startswith(("http://", "https://", "file:")) and not material.get("path"):
        raise ValueError("a material needs a url (http / https) or a path")
    if any(m.get("url") == url and url for m in lesson["materials"]):
        return lesson
    lesson["materials"].append({key: material[key] for key in ("title", "url", "path", "source", "kind", "licence",
                                                               "minutes", "why") if material.get(key)})
    return lesson


def markdown(course: dict) -> str:
    out = [f"# {course['title']}", "", f"**Goal:** {course['goal']}", "",
           f"{course['start']} → {course['end']} · {course['sessions']} sessions · "
           f"{round(course['total_minutes'] / 60, 1)} h", ""]
    for module in course["modules"]:
        out += [f"## {module['title']}", ""]
        for lesson in module["lessons"]:
            mark = " ✓" if lesson.get("done") else ""
            out.append(f"### {lesson['title']}{mark}  ")
            out.append(f"_{lesson['date']} · {lesson['minutes']} min · {lesson['kind']}"
                       f"{' · ' + lesson['bloom'] if lesson.get('bloom') else ''}_")
            out += [f"- {o}" for o in lesson["objectives"]]
            out += [f"- 📎 [{m.get('title', m.get('url'))}]({m.get('url', '')}) {m.get('licence', '')}"
                    for m in lesson["materials"] if m.get("url")]
            out.append("")
    if course.get("reviews"):
        out += ["## Spaced reviews", ""] + [f"- {r['date']}: {r['module']} ({r['minutes']} min)"
                                            for r in course["reviews"]]
    if course.get("warnings"):
        out += ["", "## Checks", ""] + [f"- {w}" for w in course["warnings"]]
    return "\n".join(out)


def ics(course: dict, start_time: str = "18:00") -> str:
    hour, minute = (int(part) for part in str(start_time or "18:00").split(":")[:2])
    stamp = datetime.utcnow().strftime("%Y%m%dT%H%M%SZ")
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//CarlEgid//teacher course//EN"]
    events = [(l["date"], l["minutes"], f"{course['title']}: {l['title']}", "; ".join(l["objectives"]))
              for l in lessons(course)]
    events += [(r["date"], r["minutes"], f"{course['title']}: review {r['module']}", r["what"])
               for r in course.get("reviews", [])]
    tag = hashlib.sha1(course["title"].encode()).hexdigest()[:10]
    for n, (day, minutes, summary, description) in enumerate(events):
        begin = datetime.fromisoformat(day).replace(hour=hour, minute=minute)
        end = begin + timedelta(minutes=minutes)
        lines += ["BEGIN:VEVENT", f"UID:carlegid-course-{tag}-{n}@local", f"DTSTAMP:{stamp}",
                  f"DTSTART:{begin:%Y%m%dT%H%M%S}", f"DTEND:{end:%Y%m%dT%H%M%S}",
                  "SUMMARY:" + _ics_text(summary[:200]), "DESCRIPTION:" + _ics_text(description[:900]),
                  "END:VEVENT"]
    lines.append("END:VCALENDAR")
    return "\r\n".join(lines) + "\r\n"
