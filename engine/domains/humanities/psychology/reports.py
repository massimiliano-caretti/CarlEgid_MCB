"""
What leaves the case store, always on the professional's request: drafts, trends, exports.

  trend(case)              the scale totals of every session in date order, and an SVG line chart
                           (engine/domains/humanities/social_science/svgplot.py) of them
  draft(case, kind, ...)   a DRAFT for the professional to review and sign: case formulation, clinical record or
                           referral letter. The narrative sections are the ones the agent wrote; the scale table,
                           the proposals with the professional's decisions, the risk flags and the observations come
                           from the store as computed. Markdown always, DOCX when python-docx is installed.
  research_rows(cases)     the anonymised research export: a random code per case (new at every export), session
                           number, days from the case's first session, scale, total, band. No label, no date, no
                           free text: the social-science agent reads it as a plain CSV.
  fhir_bundle(case)        a FHIR R4 Bundle (collection) of Observation resources for the scale totals (LOINC codes
                           where the scale has one), status "preliminary" until the professional finalises them in
                           their clinical system.

Every output carries the support note: it supports and does not replace the professional's judgement.
"""

from __future__ import annotations

import random
from datetime import date
from pathlib import Path

from engine.domains.humanities.psychology import SUPPORT_NOTE
from engine.domains.humanities.psychology.scales import SCALES

KINDS = {"formulation": "Case formulation", "record": "Clinical record", "referral": "Referral letter"}


def _sessions(case: dict) -> list[tuple[str, dict]]:
    return sorted(case.get("sessions", {}).items(), key=lambda item: (item[1].get("date", ""),
                                                                      item[1].get("started", "")))


def trend(case: dict) -> dict:
    series: dict[str, list[tuple[str, float]]] = {}
    rows = []
    for number, (_chat, session) in enumerate(_sessions(case), start=1):
        for result in session.get("scales", []):
            if result.get("total") is None:
                continue
            label = f"{session.get('date', '')} #{number}"
            series.setdefault(result.get("key", "?"), []).append((label, float(result["total"])))
            rows.append({"session": number, "date": session.get("date", ""), "scale": result.get("key"),
                         "total": result["total"], "band": result.get("band", "")})
    return {"rows": rows, "series": series}


def trend_svg(case: dict) -> str:
    from engine.domains.humanities.social_science.svgplot import line_chart

    data = trend(case)
    return line_chart({SCALES[k].name.split(" (")[-1].rstrip(")") if k in SCALES else k: v
                       for k, v in data["series"].items()},
                      title=f"Scale totals across sessions - {case.get('label', '')}", y_label="total score")


def _scale_lines(case: dict) -> list[str]:
    lines = []
    for number, (_chat, session) in enumerate(_sessions(case), start=1):
        for r in session.get("scales", []):
            total = "not totalled (incomplete)" if r.get("total") is None else f"{r['total']} ({r.get('band', '')})"
            lines.append(f"- Session {number} ({session.get('date', '')}): {r.get('scale')}: {total}")
    return lines


def _proposal_lines(case: dict) -> list[str]:
    lines = []
    for _chat, session in _sessions(case):
        for p in session.get("proposals", []):
            decision = p.get("decision") or {}
            state = (f"{decision['decision']} by the professional" + (f": {decision['text']}" if decision.get("text")
                                                                       else "")) if decision else "PENDING review"
            lines.append(f"- {p.get('code', '')} {p.get('title', '')} - confidence {p.get('confidence', '?')} - "
                         f"{state}")
    return lines


def _risk_lines(case: dict) -> list[str]:
    lines = []
    for _chat, session in _sessions(case):
        for flag in session.get("risk", []):
            review = flag.get("reviewed")
            lines.append(f"- {session.get('date', '')}: {', '.join(flag.get('categories', []))} - "
                         + (f"reviewed: {review['note']}" if review else "NOT YET REVIEWED"))
    return lines


def draft(case: dict, kind: str, sections: dict[str, str], professional: dict | None) -> str:
    if kind not in KINDS:
        raise ValueError(f"kind must be one of {', '.join(KINDS)}")
    professional = professional or {}
    lines = [f"# {KINDS[kind]} - DRAFT", "",
             f"Case: {case.get('label', '')} ({case.get('id', '')}) - prepared {date.today().isoformat()} for "
             f"{professional.get('name', 'the professional')}"
             + (f", {professional['profession']}" if professional.get("profession") else ""), "",
             f"> DRAFT to review, correct and sign. {SUPPORT_NOTE}", ""]
    for heading, text in (sections or {}).items():
        lines += [f"## {heading}", "", str(text).strip(), ""]
    for heading, body in (("Scales (computed)", _scale_lines(case)),
                          ("Proposed diagnoses and the professional's decisions", _proposal_lines(case)),
                          ("Risk flags", _risk_lines(case))):
        if body:
            lines += [f"## {heading}", ""] + body + [""]
    lines += ["---", "Signature: ______________________", ""]
    return "\n".join(lines)


def write_docx(markdown: str, target: Path) -> Path:
    """A plain Word document of the draft (headings, quotes and bullets kept)."""
    from docx import Document

    document = Document()
    for line in markdown.splitlines():
        if line.startswith("# "):
            document.add_heading(line[2:], level=1)
        elif line.startswith("## "):
            document.add_heading(line[3:], level=2)
        elif line.startswith("- "):
            document.add_paragraph(line[2:], style="List Bullet")
        elif line.startswith("> "):
            document.add_paragraph(line[2:], style="Intense Quote")
        elif line.strip() and line.strip() != "---":
            document.add_paragraph(line)
    document.save(str(target))
    return target


def research_rows(cases: list[dict], seed: int | None = None) -> list[dict]:
    """Anonymised rows: random case codes (new at every export), relative days, scale totals only."""
    rng = random.Random(seed)
    order = list(range(len(cases)))
    rng.shuffle(order)
    codes = {index: f"P{position + 1:03d}" for position, index in enumerate(order)}
    rows = []
    for index, case in enumerate(cases):
        sessions = _sessions(case)
        first = next((s.get("date") for _c, s in sessions if s.get("date")), None)
        for number, (_chat, session) in enumerate(sessions, start=1):
            days = ((date.fromisoformat(session["date"]) - date.fromisoformat(first)).days
                    if first and session.get("date") else None)
            for result in session.get("scales", []):
                if result.get("total") is None:
                    continue
                rows.append({"case_code": codes[index], "session": number, "day": days,
                             "scale": result.get("key"), "total": result["total"], "band": result.get("band", "")})
    return sorted(rows, key=lambda r: (r["case_code"], r["session"], r["scale"]))


def fhir_bundle(case: dict) -> dict:
    entries = []
    for _chat, session in _sessions(case):
        for result in session.get("scales", []):
            if result.get("total") is None:
                continue
            scale = SCALES.get(result.get("key", ""))
            code = {"text": f"{result.get('scale')} total score"}
            if scale and scale.loinc:
                code["coding"] = [{"system": "http://loinc.org", "code": scale.loinc,
                                   "display": f"{scale.name} total score"}]
            resource = {
                "resourceType": "Observation", "status": "preliminary",
                "category": [{"coding": [{"system": "http://terminology.hl7.org/CodeSystem/observation-category",
                                          "code": "survey"}]}],
                "code": code, "subject": {"display": f"case {case.get('id', '')}"},
                "valueInteger": int(result["total"]), "note": [{"text": SUPPORT_NOTE}]}
            # FHIR forbids empty strings: an unknown date or band is left out, not sent as ""
            if session.get("date"):
                resource["effectiveDateTime"] = session["date"]
            if result.get("band"):
                resource["interpretation"] = [{"text": result["band"]}]
            entries.append({"resource": resource})
    return {"resourceType": "Bundle", "type": "collection", "entry": entries}
