"""
The report object (docs/ARGUS.md section 6; schema/argus_report.schema.json): every key always present, computed
parts from the code, interpretive parts from the synthesis (verified quotes only), in the output language.
"""

from __future__ import annotations

from engine.domains.humanities.argus import inoculation, report_parts, scoring
from engine.domains.humanities.argus.findings import Finding
from engine.domains.humanities.argus.lexical import LexicalProfile
from engine.domains.humanities.argus.report_parts import FALLACY_LIKE, pick

SUMMARY_LEXICAL = ("Rule-based reading only (no model): {count} signals; score {score}/100 ({band}). {top}",
                   "Sola lettura a regole (nessun modello): {count} segnali; punteggio {score}/100 ({band}). {top}")


def _in(span: tuple[int, int], finding: Finding) -> bool:
    return any(span[0] <= quote.start < span[1] for quote in finding.quotes)


def _detailed(text: str, spans: list[tuple[int, int]], findings: list[Finding], synthesis: dict | None,
              language: str) -> list[dict]:
    notes = {int(item.get("section") or 0): str(item.get("assessment") or "")
             for item in (synthesis or {}).get("sections") or [] if isinstance(item, dict)}
    rows = []
    for index, span in enumerate(spans, 1):
        inside = [item for item in findings if _in(span, item)]
        excerpt = " ".join(text[span[0]:span[1]].split())
        rows.append({"section": index, "start": span[0], "end": span[1],
                     "excerpt": excerpt[:160] + ("…" if len(excerpt) > 160 else ""),
                     "techniques": [item.technique for item in inside],
                     "weight": round(sum(scoring.weight(item) for item in inside), 2),
                     "assessment": notes.get(index, "")})
    return rows


def _recommendations(findings: list[Finding], synthesis: dict | None, language: str) -> dict:
    tips, seen = [], set()
    for item in sorted(findings, key=lambda f: -scoring.weight(f)):
        if item.technique in seen or len(tips) >= 6:
            continue
        seen.add(item.technique)
        tips.append({"technique": item.technique, "tip": inoculation.tip(item.technique, item.family, language)})
    for row in (synthesis or {}).get("inoculation") or []:
        if isinstance(row, dict) and row.get("tip") and len(tips) < 9:
            tips.append({"technique": str(row.get("technique") or ""), "tip": str(row["tip"]), "source": "model"})
    reading = [str(item) for item in (synthesis or {}).get("recommendations") or [] if str(item).strip()]
    if not reading:
        reading = [pick(language, "Read the claims apart from their wording; look up the sources named; compare with "
                                  "a source of another orientation.",
                        "Leggi le affermazioni separate dalle parole che le vestono; cerca le fonti citate; confronta "
                        "con una fonte di orientamento diverso.")]
    return {"how_to_read": reading, "inoculation": tips,
            "framework": "inoculation theory (McGuire 1961; Roozenbeek & van der Linden 2019, 2022)"}


def _framing(findings: list[Finding], synthesis: dict | None, lexical: LexicalProfile) -> dict:
    framing = dict((synthesis or {}).get("framing") or {})
    for key in ("problem_definition", "causal_interpretation", "moral_evaluation", "treatment", "salience"):
        framing.setdefault(key, "")
    framing.setdefault("frames", [])
    framing.setdefault("episodic_or_thematic", "none")
    framing.setdefault("moral_foundations", [])
    framing.setdefault("quotes", [])
    framing["framing_devices"] = [item.to_dict() for item in findings if item.family == "framing"]
    framing["metaphor_cues"] = list(dict.fromkeys(hit.text for hit in lexical.hits.get("war_metaphor", [])))[:6]
    framing["framework"] = "Entman 1993; Lakoff 2004; Iyengar 1991; Semetko & Valkenburg 2000; Haidt & Graham 2007"
    return framing


def _narrative(findings: list[Finding], synthesis: dict | None) -> dict:
    narrative = dict((synthesis or {}).get("narrative") or {})
    for key in ("heroes", "villains", "victims"):
        narrative.setdefault(key, [])
    narrative.setdefault("arc", "")
    narrative.setdefault("moral", "")
    narrative["devices"] = [item.to_dict() for item in findings if item.family == "narrative"]
    narrative["framework"] = "Narrative Policy Framework (Jones & McBeth 2010); Greimas 1966; Stone 1989"
    return narrative


def _summary(findings: list[Finding], synthesis: dict | None, score: int, band: str, language: str) -> str:
    text = str((synthesis or {}).get("summary") or "").strip()
    if text:
        return text
    top = sorted(findings, key=lambda f: -scoring.weight(f))[:3]
    names = ", ".join(item.entry.label(language) for item in top)
    lead = pick(language, f"Main signals: {names}.", f"Segnali principali: {names}.") if top else ""
    en, it = SUMMARY_LEXICAL
    return pick(language, en, it).format(count=len(findings), score=score, band=band, top=lead).strip()


def _explanation(findings: list[Finding], lexical: LexicalProfile, score: int, band: str, density: float,
                 language: str) -> str:
    top = sorted(findings, key=lambda f: -scoring.weight(f))[:3]
    names = ", ".join(f"{item.entry.label(language)} ({scoring.weight(item):.2f})" for item in top) or "-"
    if language == "it":
        return (f"Punteggio {score}/100 ({band}): {len(findings)} risultati verificati, densità pesata {density} per 100 "
                f"parole, intensità lessicale {lexical.lexical_intensity}. Contributi maggiori: {names}. Il peso di "
                "ogni risultato è gravità x confidenza x legittimità; la formula è in method.score_formula. La "
                "taratura privilegia la sottostima: testi neutri e persuasione legittima restano bassi.")
    return (f"Score {score}/100 ({band}): {len(findings)} verified findings, weighted density {density} per 100 words, "
            f"lexical intensity {lexical.lexical_intensity}. Largest contributions: {names}. Each finding weighs "
            "severity x confidence x legitimacy; the formula is in method.score_formula. The calibration prefers "
            "under-estimation: neutral texts and legitimate persuasion stay low.")


def _discourse(findings: list[Finding], synthesis: dict | None, lexical: LexicalProfile) -> dict:
    discourse = dict((synthesis or {}).get("discourse") or {})
    for key in ("text", "discursive_practice", "social_practice", "implicit_ideology"):
        discourse.setdefault(key, "")
    discourse.setdefault("agency", [])
    discourse.setdefault("identity_groups", [])
    discourse["hidden_agency"] = {
        "agentless_passives": [hit.text for hit in lexical.hits.get("agentless_passive", [])][:6],
        "nominalisations": [hit.text for hit in lexical.hits.get("nominalisation", [])][:6]}
    discourse["devices"] = [item.to_dict() for item in findings if item.family == "discourse"]
    discourse["framework"] = "Fairclough 1992 (three dimensions); van Dijk 1998, 2006; Martin & White 2005; Hyland 2005"
    return discourse


def assemble(text: str, lexical: LexicalProfile, findings: list[Finding], synthesis: dict | None,
             spans: list[tuple[int, int]], method: dict, language: str, *, title: str = "", source: dict | None = None,
             failed_calls: int = 0, total_calls: int = 0, faithful_summary: str = "",
             held_back: list[Finding] = ()) -> dict:
    """The report, its keys in the owner's order (score, summary, techniques, framing, omissions, ratio, narrative,
    fallacies, biases, detailed findings, recommendations), then Argus's extra fields."""
    score, density = scoring.overall(findings, lexical, list(held_back))
    band = scoring.band(score)
    shown_band = band if language != "it" else scoring.BANDS_IT[band]
    dropped = method.get("dropped_unverified", 0) + method.get("rejected_by_sceptic", 0)
    omissions = [dict(row, source="model") for row in (synthesis or {}).get("omissions") or [] if isinstance(row, dict)]
    narrative = _narrative(findings, synthesis)
    narrative["emotional_arc"] = report_parts.emotional_arc(lexical, spans)
    return {
        "overall_manipulation_score": score,
        "summary": _summary(findings, synthesis, score, shown_band, language),
        "detected_techniques": [item.to_dict(language) for item in findings],
        "framing_analysis": _framing(findings, synthesis, lexical),
        "omissions_and_absences": report_parts.absences(lexical, findings, language) + omissions,
        "emotional_vs_rational_ratio": scoring.emotional_ratio(findings, lexical),
        "narrative_structure": narrative,
        "logical_fallacies": [item.to_dict(language) for item in findings
                              if item.family in ("fallacy", "scheme") or item.technique in FALLACY_LIKE],
        "cognitive_biases_exploited": report_parts.derived_biases(findings, language),
        "detailed_findings": _detailed(text, spans, findings, synthesis, language),
        "recommendations": _recommendations(findings, synthesis, language),
        # Argus's extra fields
        "band": shown_band,
        "score_explanation": _explanation(findings, lexical, score, shown_band, density, language),
        "subtlety_score": scoring.subtlety(findings, lexical),
        "confidence": scoring.confidence(findings, lexical, method.get("proposed_quotes", 0), dropped,
                                         failed_calls, total_calls),
        "faithful_summary": faithful_summary,
        # model-only findings past the budget: shown, never scored (pipeline.budget)
        "possible_signals": [item.to_dict(language) for item in held_back],
        "persuasion_vs_manipulation": str((synthesis or {}).get("persuasion_vs_manipulation") or ""),
        "technique_density": scoring.technique_density(findings, lexical.words),
        "weighted_density": density,
        "discourse_analysis": _discourse(findings, synthesis, lexical),
        "language_analysis": report_parts.language_analysis(lexical),
        "indoctrination_markers": report_parts.indoctrination(findings, language),
        "title": title, "source": source or {}, "language": language,
        "method": method,
        "limitations": report_parts.limitations(language, [str(x) for x in (synthesis or {}).get("limitations") or []],
                                                method.get("depth") == "lexical"),
    }
