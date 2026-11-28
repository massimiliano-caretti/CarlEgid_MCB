"""
The report as Markdown, in English or Italian, in the owner's section order (score, summary, techniques, framing,
omissions, ratio, narrative, fallacies, biases, detailed findings, recommendations), then Argus's extra sections.
Quotes stay in the text's language; every quote shows its character offsets.
"""

from __future__ import annotations

from engine.domains.humanities.argus.taxonomy import CATALOGUE, family_label

LABELS = {
    "title": ("Argus analysis", "Analisi Argus"), "score": ("Overall Manipulation Score", "Punteggio complessivo di manipolazione"),
    "summary": ("Summary", "Sintesi"), "techniques": ("Detected Techniques", "Tecniche rilevate"),
    "framing": ("Framing Analysis", "Analisi del framing"), "omissions": ("Omissions & Absences", "Omissioni e assenze"),
    "ratio": ("Emotional vs Rational Ratio", "Rapporto emotivo / razionale"),
    "narrative": ("Narrative Structure", "Struttura narrativa"), "fallacies": ("Logical Fallacies", "Fallacie logiche"),
    "biases": ("Cognitive Biases Exploited", "Bias cognitivi sfruttati"),
    "detailed": ("Detailed Findings", "Risultati dettagliati"), "recommendations": ("Recommendations", "Raccomandazioni"),
    "faithful": ("Neutral reading (before judgement)", "Lettura neutra (prima del giudizio)"),
    "discourse": ("Discourse and agency", "Discorso e agentività"), "language": ("Language profile", "Profilo linguistico"),
    "indoctrination": ("Indoctrination markers", "Marcatori di indottrinamento"), "method": ("Method", "Metodo"),
    "limitations": ("Limitations", "Limiti"), "none": ("None found.", "Nessuno rilevato."),
    "possible": ("Possible signals (model only, not counted in the score)",
                 "Segnali possibili (solo dal modello, non contati nel punteggio)"),
    "subtlety": ("Subtlety", "Sottigliezza"), "confidence": ("Confidence of the analysis", "Affidabilità dell'analisi"),
    "benign": ("Benign reading", "Lettura benevola"), "questions": ("Critical questions", "Domande critiche"),
    "argument": ("The argument laid out", "L'argomento ricostruito"), "form": ("form", "forma"),
    "failed": ("failed check", "controllo non superato"), "so": ("therefore", "quindi"),
    "how": ("How to read it", "Come leggerlo"), "inoculation": ("Prebunking tips", "Consigli di prebunking"),
    "problem": ("Problem definition", "Definizione del problema"), "cause": ("Causal attribution", "Attribuzione causale"),
    "moral": ("Moral evaluation", "Valutazione morale"), "treatment": ("Suggested treatment", "Rimedio suggerito"),
    "salience": ("Salience", "Salienza"), "foregrounded": ("Foregrounded", "In primo piano"),
    "invisible": ("Made invisible", "Reso invisibile"), "frames": ("Frames", "Cornici"),
    "heroes": ("Heroes", "Eroi"), "villains": ("Villains", "Cattivi"), "victims": ("Victims", "Vittime"),
    "arc": ("Arc", "Arco"), "emotional_arc": ("Emotional arc (valence / arousal per section)",
                                            "Arco emotivo (valenza / attivazione per sezione)"),
    "levels": ("confidence", "confidenza"), "via": ("via", "tramite"),
}
LEVELS_IT = {"high": "alta", "medium": "media", "low": "bassa"}


def _t(key: str, language: str) -> str:
    en, it = LABELS[key]
    return it if language == "it" else en


def _quote(quote: dict | None) -> str:
    if not quote:
        return ""
    return f"«{quote['text']}» [{quote['start']}-{quote['end']}]"


def _argument(argument: dict, language: str) -> list[str]:
    """The argument pass's reconstruction: premises -> conclusion, its abstract form and the check it failed."""
    premises = " + ".join(f"\"{item}\"" for item in argument.get("premises") or [])
    step = f"{premises} -> {_t('so', language)} \"{argument.get('conclusion', '')}\"" if premises else \
        f"\"{argument.get('conclusion', '')}\""
    lines = [f"  - *{_t('argument', language)}:* {step}"]
    extra = [f"{_t('form', language)}: {argument['form']}" if argument.get("form") else "",
             f"{_t('failed', language)}: {argument['failed_check']}" if argument.get("failed_check") else ""]
    if any(extra):
        lines.append("    " + "; ".join(part for part in extra if part))
    return lines


def _technique(row: dict, language: str) -> list[str]:
    level = row.get("confidence_level", "")
    level = LEVELS_IT.get(level, level) if language == "it" else level
    head = (f"- **{row['technique']}** ({family_label(row['category'], language)}) — {_t('levels', language)} "
            f"{level} ({row['confidence']:.2f}), {row['legitimacy']}")
    lines = [head] + [f"  - {_quote(q)}" for q in row.get("quotes", [])[:3]]
    if row.get("explanation"):
        lines.append(f"  - {row['explanation']}")
    if row.get("benign_reading"):
        lines.append(f"  - *{_t('benign', language)}:* {row['benign_reading']}")
    if row.get("argument"):
        lines += _argument(row["argument"], language)
    if row.get("critical_questions"):
        lines.append(f"  - *{_t('questions', language)}:* " + " ".join(row["critical_questions"]))
    return lines


def _section(title: str, body: list[str], language: str) -> list[str]:
    return [f"## {title}", *(body or [_t("none", language)]), ""]


def _framing(framing: dict, language: str) -> list[str]:
    rows = [(key, framing.get(field) or "") for key, field in (
        ("problem", "problem_definition"), ("cause", "causal_interpretation"), ("moral", "moral_evaluation"),
        ("treatment", "treatment"), ("salience", "salience"), ("foregrounded", "foregrounded"),
        ("invisible", "made_invisible"))]
    lines = [f"- **{_t(key, language)}:** {value}" for key, value in rows if value]
    if framing.get("frames"):
        lines.append(f"- **{_t('frames', language)}:** " + ", ".join(framing["frames"]))
    if framing.get("episodic_or_thematic") not in (None, "", "none"):
        lines.append(f"- Iyengar: {framing['episodic_or_thematic']}")
    if framing.get("moral_foundations"):
        lines.append("- Moral foundations: " + ", ".join(framing["moral_foundations"]))
    lines += [f"  - {_quote(q)}" for q in framing.get("quotes", [])[:3]]
    return lines + [line for row in framing.get("framing_devices", []) for line in _technique(row, language)]


def _narrative(narrative: dict, language: str) -> list[str]:
    lines = []
    for key in ("heroes", "villains", "victims"):
        actors = narrative.get(key) or []
        if actors:
            lines.append(f"- **{_t(key, language)}:** " + "; ".join(
                f"{a['actor']}" + (f" {_quote(a.get('quote'))}" if a.get("quote") else "") for a in actors))
    for key in ("arc", "moral"):
        if narrative.get(key):
            lines.append(f"- **{_t(key, language) if key == 'arc' else _t('moral', language)}:** {narrative[key]}")
    arc = narrative.get("emotional_arc") or []
    if len(arc) > 1 or (arc and arc[0]["arousal"]):
        lines.append(f"- **{_t('emotional_arc', language)}:** " + " → ".join(
            f"§{row['section']} {row['valence']:+.2f}/{row['arousal']}" for row in arc))
    return lines + [line for row in narrative.get("devices", []) for line in _technique(row, language)]


def markdown(report: dict) -> str:
    language = report.get("language") or "en"
    title = report.get("title") or _t("title", language)
    ratio = report["emotional_vs_rational_ratio"]
    out = [f"# {title}", "",
           f"**{_t('score', language)}: {report['overall_manipulation_score']}/100** ({report['band']}) · "
           f"{_t('subtlety', language)} {report['subtlety_score']}/100 · {_t('confidence', language)} "
           f"{report['confidence']:.2f}", "", report.get("score_explanation", ""), ""]
    out += _section(_t("summary", language), [report["summary"]] + (
        [report["persuasion_vs_manipulation"]] if report.get("persuasion_vs_manipulation") else []), language)
    out += _section(_t("techniques", language), [line for row in report["detected_techniques"]
                                                 for line in _technique(row, language)], language)
    out += _section(_t("framing", language), _framing(report["framing_analysis"], language), language)
    out += _section(_t("omissions", language), [f"- ({row.get('kind', '')}) {row.get('hypothesis', '')} — "
                                                f"*{row.get('question', '')}*" for row in report["omissions_and_absences"]],
                    language)
    share = ratio.get("emotional_share")
    out += _section(_t("ratio", language), [
        f"- {ratio['label']}: " + ("n/a" if share is None else f"{round(100 * share)}% / {round(100 - 100 * share)}%")
        + f" ({ratio['emotional_markers']} vs {ratio['rational_markers']} markers)"], language)
    out += _section(_t("narrative", language), _narrative(report["narrative_structure"], language), language)
    out += _section(_t("fallacies", language), [line for row in report["logical_fallacies"]
                                                for line in _technique(row, language)], language)
    out += _section(_t("biases", language), [
        f"- **{row['bias']}** ({row['confidence']:.2f}) {_t('via', language)} "
        + ", ".join(CATALOGUE[v].label(language) for v in row["via"] if v in CATALOGUE)
        + "".join(f" {_quote(q)}" for q in row["quotes"][:1]) for row in report["cognitive_biases_exploited"]], language)
    out += _section(_t("detailed", language), [
        f"- **§{row['section']}** [{row['start']}-{row['end']}] «{row['excerpt']}» — "
        + (", ".join(row["techniques"]) or "—") + (f". {row['assessment']}" if row.get("assessment") else "")
        for row in report["detailed_findings"]], language)
    recs = report["recommendations"]
    out += _section(_t("recommendations", language), [f"**{_t('how', language)}**"] + [f"- {x}" for x in recs["how_to_read"]]
                    + [f"**{_t('inoculation', language)}**"] + [f"- {row['tip']}" for row in recs["inoculation"]], language)
    if report.get("possible_signals"):
        out += _section(_t("possible", language), [
            f"- {row['technique']} ({row['confidence']:.2f})" + "".join(f" {_quote(q)}" for q in row["quotes"][:1])
            for row in report["possible_signals"]], language)
    if report.get("faithful_summary"):
        out += _section(_t("faithful", language), [report["faithful_summary"]], language)
    discourse = report.get("discourse_analysis") or {}
    agency = [f"- {row['actor']}: {row['role']}" + (f" {_quote(row.get('quote'))}" if row.get("quote") else "")
              for row in discourse.get("agency", [])]
    levels = [f"- {key}: {discourse[key]}" for key in ("text", "discursive_practice", "social_practice",
                                                         "implicit_ideology") if discourse.get(key)]
    if agency or levels:
        out += _section(_t("discourse", language), levels + agency, language)
    if report.get("indoctrination_markers"):
        out += _section(_t("indoctrination", language), [
            f"- **{row['marker']}** ({row['confidence']:.2f}): " + ", ".join(row["signs"])
            + "".join(f" {_quote(q)}" for q in row["quotes"][:1]) for row in report["indoctrination_markers"]], language)
    method = report["method"]
    out += _section(_t("method", language), [
        f"- Argus {method['argus_version']}, depth {method['depth']}, model {method.get('model') or '-'}, "
        f"{method['chunks']} chunk(s), {method['words']} words, {method['seconds']} s",
        f"- passes: {' → '.join(method['passes'])}",
        f"- quotes proposed {method['proposed_quotes']}, dropped as unverifiable {method['dropped_unverified']}, "
        f"rejected by the sceptic {method['rejected_by_sceptic']}, "
        f"held back as possible signals {method.get('held_back_model_only', 0)}"]
        + [f"- {item}" for item in method.get("failures", [])], language)
    out += _section(_t("limitations", language), [f"- {item}" for item in report["limitations"]], language)
    return "\n".join(out).rstrip() + "\n"
