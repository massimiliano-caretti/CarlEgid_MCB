"""
The deterministic parts of the report (docs/ARGUS.md section 6): language analysis, derived biases and indoctrination
markers, rule-based absences, the text's sections and the standing limitations, in English or Italian.
"""

from __future__ import annotations

import re

from engine.domains.humanities.argus.findings import Finding
from engine.domains.humanities.argus.inoculation import EXPLOITS, SIGNS_OF
from engine.domains.humanities.argus.lexical import WORD as WORD_RE, LexicalProfile
from engine.domains.humanities.argus.lexicon import fold, matchers
from engine.domains.humanities.argus.taxonomy import CATALOGUE

MAX_SECTIONS = 8
EXAMPLES = 4
PARAGRAPH = re.compile(r"\n\s*\n")

WORDS = {
    "no_counter": ("No counter-argument or opposing view is acknowledged.",
                   "Non viene riconosciuto alcun controargomento né punto di vista opposto.",
                   "What would the strongest opponent say, and why is it absent?",
                   "Cosa direbbe l'oppositore più forte, e perché manca?"),
    "no_source": ("Factual claims come with no named source or data.",
                  "Le affermazioni fattuali non hanno fonti o dati nominati.",
                  "Where do these claims come from, and can they be checked?",
                  "Da dove vengono queste affermazioni, e si possono verificare?"),
    "no_base": ("Numbers appear without their base, period or comparison.",
                "Compaiono numeri senza base, periodo o termine di confronto.",
                "Out of how many, compared with what, over which period?",
                "Su quanti, rispetto a cosa, in quale periodo?"),
    "no_agent": ("Several actions are told without who did them.",
                 "Diverse azioni sono raccontate senza dire chi le ha compiute.",
                 "Who decided or did these things?", "Chi ha deciso o fatto queste cose?"),
}
LIMITATIONS = (
    ("Findings are readings of the text with an estimated confidence, not verdicts; the confidence is not a "
     "calibrated probability.",
     "I risultati sono letture del testo con una confidenza stimata, non verdetti; la confidenza non è una probabilità "
     "calibrata."),
    ("Argus does not judge whether contested claims are true; omissions are hypotheses to check.",
     "Argus non giudica se le affermazioni contestate siano vere; le omissioni sono ipotesi da verificare."),
    ("Irony, satire and reported speech can be misread; the rule layer covers Italian and English only.",
     "Ironia, satira e discorso riportato possono essere fraintesi; lo strato di regole copre solo italiano e inglese."),
)
FALLACY_LIKE = frozenset({"straw_man", "false_dilemma", "red_herring", "whataboutism", "appeal_to_hypocrisy",
                          "causal_oversimplification", "consequential_oversimplification", "appeal_to_authority",
                          "appeal_to_popularity", "loaded_question", "guilt_by_association"})


def pick(language: str, en: str, it: str) -> str:
    return it if language == "it" else en


def _examples(lexical: LexicalProfile, family: str) -> list[str]:
    return list(dict.fromkeys(hit.text for hit in lexical.hits.get(family, [])))[:EXAMPLES]


def language_analysis(lexical: LexicalProfile) -> dict:
    """Counts, rates and examples of every marker family, with the modality, appraisal and metadiscourse profiles."""
    families = sorted(family for family in lexical.hits if family not in ("analyser_injection",))
    markers = {family: {"count": lexical.count(family), "per_100_words": lexical.per100(lexical.count(family)),
                        "examples": _examples(lexical, family)} for family in families}
    euphemisms = matchers(lexical.language).module.EUPHEMISMS
    plain = {fold(key): value for key, value in euphemisms.items()}
    hedges, boosters = lexical.count("hedges"), lexical.count("boosters")
    return {
        "language": lexical.language, "words": lexical.words, "sentences": len(lexical.sentences),
        "markers": markers,
        "modality": {"deontic": lexical.count("deontic"), "epistemic_certainty": boosters,
                     "epistemic_hedging": hedges,
                     "certainty_balance": round((boosters - hedges) / (boosters + hedges), 2) if hedges + boosters else 0.0},
        "appraisal": {"affect_positive": lexical.emotive_positive, "affect_negative": lexical.emotive_negative,
                      "graduation_force": lexical.count("intensifiers") + lexical.count("absolutes"),
                      "engagement_monogloss_cues": boosters + lexical.count("false_consensus"),
                      "engagement_heterogloss_cues": hedges + lexical.count("concession") + lexical.attributed_quotes,
                      "framework": "Martin & White 2005"},
        "metadiscourse": {"hedges": hedges, "boosters": boosters, "engagement_markers": lexical.count("engagement"),
                          "attitude_markers": lexical.emotive, "framework": "Hyland 2005"},
        "pronoun_polarisation": lexical.polarisation(),
        "quotations": {"attributed": lexical.attributed_quotes, "unattributed": lexical.unattributed_quotes,
                       "report_verbs_neutral": lexical.count("report_neutral"),
                       "report_verbs_slanted": lexical.count("report_slanted")},
        "euphemisms": [{"text": hit.text, "plainly": plain.get(fold(" ".join(hit.text.split())), "")}
                       for hit in lexical.hits.get("euphemism", [])][:EXAMPLES],
        "exclamations": lexical.exclamations, "all_caps_words": lexical.caps_words,
        "repeated_phrases": [{"phrase": hits[0].text, "times": count} for _, count, hits in lexical.repeated],
        "lexical_intensity": lexical.lexical_intensity, "overtness": round(lexical.overtness, 2),
    }


def derived_biases(findings: list[Finding], language: str) -> list[dict]:
    """The bias findings, then the biases the other findings lean on (inoculation.EXPLOITS), with the evidence."""
    rows: dict[str, dict] = {}
    for item in findings:
        targets = (item.technique,) if item.family == "bias" else EXPLOITS.get(item.technique, ())
        for bias in targets:
            row = rows.setdefault(bias, {"id": bias, "bias": CATALOGUE[bias].label(language), "via": [],
                                         "quotes": [], "confidence": 0.0})
            row["via"].append(item.technique)
            row["quotes"] += [q.to_dict() for q in item.quotes[:1]]
            row["confidence"] = round(max(row["confidence"], item.confidence * (1.0 if item.family == "bias" else 0.8)), 2)
    for row in rows.values():
        row["via"] = list(dict.fromkeys(row["via"]))
        row["quotes"] = row["quotes"][:3]
    return sorted(rows.values(), key=lambda row: -row["confidence"])


def indoctrination(findings: list[Finding], language: str) -> list[dict]:
    rows: dict[str, dict] = {}
    for item in findings:
        marker = item.technique if item.family == "indoctrination" else SIGNS_OF.get(item.technique)
        if not marker:
            continue
        row = rows.setdefault(marker, {"id": marker, "marker": CATALOGUE[marker].label(language),
                                       "framework": CATALOGUE[marker].refs, "signs": [], "quotes": [], "confidence": 0.0})
        row["signs"].append(item.technique)
        row["quotes"] += [q.to_dict() for q in item.quotes[:1]]
        row["confidence"] = round(max(row["confidence"], item.confidence * (1.0 if item.family == "indoctrination" else 0.7)), 2)
    return list(rows.values())


def absences(lexical: LexicalProfile, findings: list[Finding], language: str) -> list[dict]:
    """Absences the rules can see (always as hypotheses with the question to ask)."""
    found = []
    claims = lexical.count("boosters") + lexical.count("absolutes") + len(findings)
    if lexical.words >= 80 and not lexical.count("concession") and claims >= 3:
        found.append(("counterargument", "no_counter"))
    if lexical.words >= 80 and not lexical.count("evidence") and not lexical.attributed_quotes and claims >= 3:
        found.append(("evidence", "no_source"))
    if lexical.count("statistic_without_base"):
        found.append(("context", "no_base"))
    if lexical.count("agentless_passive") >= 3:
        found.append(("agent", "no_agent"))
    rows = []
    for kind, key in found:
        en, it, question_en, question_it = WORDS[key]
        rows.append({"kind": kind, "hypothesis": pick(language, en, it), "question": pick(language, question_en, question_it),
                     "source": "lexical"})
    return rows


def sections(text: str, chunk_spans: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """The text's sections: its paragraphs, merged in order until there are at most MAX_SECTIONS (else the chunks)."""
    spans, start = [], 0
    for match in PARAGRAPH.finditer(text):
        if text[start:match.start()].strip():
            spans.append((start, match.start()))
        start = match.end()
    if text[start:].strip():
        spans.append((start, len(text)))
    if len(spans) <= 1 and len(chunk_spans) > 1:
        spans = list(chunk_spans)
    while len(spans) > MAX_SECTIONS:
        sizes = [spans[i + 1][1] - spans[i][0] for i in range(len(spans) - 1)]
        i = sizes.index(min(sizes))
        spans[i:i + 2] = [(spans[i][0], spans[i + 1][1])]
    return spans or [(0, len(text))]


def limitations(language: str, extra: list[str], lexical_only: bool) -> list[str]:
    rows = [pick(language, en, it) for en, it in LIMITATIONS]
    if lexical_only:
        rows.append(pick(language, "Lexical depth: no model was used, so only rule-detectable signals are reported.",
                         "Profondità lessicale: nessun modello usato, quindi solo i segnali rilevabili da regole."))
    return rows + [item for item in extra if item]


def emotional_arc(lexical: LexicalProfile, spans: list[tuple[int, int]]) -> list[dict]:
    """Per section: valence (-1..1, positive minus negative emotive words over their total) and arousal (charged
    markers per 100 words: emotive, fear, urgency, dehumanising, intensifiers, exclamations), the narrative's
    emotional curve (Russell 1980's two dimensions, measured from the lexicon)."""
    charged = ("fear", "urgency", "dehumanising", "intensifiers")
    rows = []
    for index, (start, end) in enumerate(spans, 1):
        def inside(family: str) -> list:
            return [hit for hit in lexical.hits.get(family, []) if start <= hit.start < end]
        emotive = inside("emotive")
        valences = [matchers(lexical.language).emotive_valence.get(fold(" ".join(hit.text.split())), -1)
                    for hit in emotive]
        words = max(1, len(WORD_RE.findall(lexical.text[start:end])))
        marks = len(emotive) + sum(len(inside(family)) for family in charged) + lexical.text[start:end].count("!")
        rows.append({"section": index, "valence": round(sum(valences) / len(valences), 2) if valences else 0.0,
                     "arousal": round(100.0 * marks / words, 1), "words": words})
    return rows


def confidence_level(value: float) -> str:
    return "high" if value >= 0.7 else "medium" if value >= 0.45 else "low"
