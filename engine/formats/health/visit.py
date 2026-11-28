"""
Preparing a doctor's visit from the user's own record (engine/formats/health/records.py): a one-page summary computed by
code, plus the standard questions to ask, as Markdown the user can print or show.

  summary(record, months=12)   current medicines; results out of the report's range in the period (latest per
                               analyte); analytes with two or more results and their change; home measurements of
                               the last 30 days (mean, min, max per kind)
  markdown(summary, reason, questions)   the page: reason for the visit, the summary, the questions (the standard
                               ones + the user's own), space for the doctor's answers

The page lists values, never interpretations: what they mean is the doctor's job.
"""

from __future__ import annotations

from datetime import date, timedelta

from engine.formats.health import trends, units
from engine.formats.health.labs import BY_KEY
from engine.formats.health.privacy import NOT_A_MEDICAL_DEVICE
from engine.formats.health.records import MEASURES

STANDARD_QUESTIONS = (
    "What do these results mean for me, and do any of them need a follow-up test? When?",
    "Do my current medicines (doses, timing) still fit? Can any of them interact with each other?",
    "Which side effects should make me call you?",
    "Is there anything I should change (diet, activity, sleep) and how will we measure whether it works?",
    "Which vaccinations or screenings am I due for?",
    "When should I come back, and which signs mean I should come earlier or call 112?",
)


def _since(months: int) -> str:
    return (date.today() - timedelta(days=int(months * 30.44))).isoformat()


def summary(record: dict, months: int = 12) -> dict:
    start = _since(months)
    labs = [r for r in record.get("labs", []) if str(r.get("date", "")) >= start]
    latest: dict[str, dict] = {}
    for row in sorted(labs, key=lambda r: r.get("date", "")):
        latest[row.get("analyte") or row.get("name", "?")] = row
    abnormal = [{"analyte": BY_KEY[k].name if k in BY_KEY else row.get("name", k), "value": row.get("value"),
                 "unit": row.get("unit", ""), "range": row.get("range_text", ""), "flag": row.get("flag"),
                 "date": row.get("date")} for k, row in latest.items() if row.get("flag") in ("H", "L")]
    changes = []
    for key in sorted({r.get("analyte") for r in record.get("labs", []) if r.get("analyte")}):
        series = trends.lab_series(record, key)
        if len(series.points) >= 2:
            stats = trends.statistics(series)
            changes.append({"analyte": series.label, "unit": series.unit, "first": stats["first"],
                            "last": stats["last"], "change": stats["change"]})
    recent = (date.today() - timedelta(days=30)).isoformat()
    measures = {}
    for kind in MEASURES:
        values = [float(m["value"]) for m in record.get("measures", [])
                  if m.get("kind") == kind and str(m.get("time", "")) >= recent]
        if values:
            measures[kind] = {"label": MEASURES[kind][0], "unit": MEASURES[kind][1], "count": len(values),
                              "mean": units.rounded(sum(values) / len(values), 4), "min": min(values),
                              "max": max(values)}
    medicines = [{k: m.get(k) for k in ("name", "active_ingredient", "dose", "schedule", "start") if m.get(k)}
                 for m in record.get("medicines", []) if not m.get("stop")]
    return {"period_from": start, "medicines": medicines, "out_of_range": abnormal, "changes": changes,
            "home_measurements_30_days": measures}


def markdown(data: dict, reason: str = "", questions: list[str] | None = None, title: str = "Visit") -> str:
    lines = [f"# {title}", "", f"_{NOT_A_MEDICAL_DEVICE} Values as recorded; their meaning is for the doctor._", ""]
    if reason:
        lines += ["## Reason for the visit", "", reason.strip(), ""]
    lines += ["## Current medicines", ""]
    lines += [f"- {m.get('name', '')}" + (f" ({m['active_ingredient']})" if m.get("active_ingredient") else "") +
              (f": {m['dose']}" if m.get("dose") else "") + (f", {m['schedule']}" if m.get("schedule") else "")
              for m in data["medicines"]] or ["- none recorded"]
    lines += ["", f"## Results out of the report's range (since {data['period_from']})", ""]
    lines += [f"- {a['analyte']}: {a['value']} {a['unit']} ({a['flag']}; range {a['range'] or 'not given'}; "
              f"{a['date']})" for a in data["out_of_range"]] or ["- none"]
    lines += ["", "## Changes over time", ""]
    lines += [f"- {c['analyte']}: {c['first']['value']} ({c['first']['date']}) -> {c['last']['value']} "
              f"({c['last']['date']}) {c['unit']}" for c in data["changes"]] or ["- fewer than two results per analyte"]
    lines += ["", "## Home measurements (last 30 days)", ""]
    lines += [f"- {m['label']}: mean {m['mean']} {m['unit']} (min {m['min']}, max {m['max']}, {m['count']} readings)"
              for m in data["home_measurements_30_days"].values()] or ["- none recorded"]
    lines += ["", "## Questions to ask", ""]
    lines += [f"{n}. {q}" for n, q in enumerate(list(questions or []) + list(STANDARD_QUESTIONS), 1)]
    lines += ["", "## The doctor's answers", "", "", ""]
    return "\n".join(lines)
