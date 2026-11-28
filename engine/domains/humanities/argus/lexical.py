"""
The DETERMINISTIC layer: what rules can say about a text with no model (docs/ARGUS.md section 2, D and B).

  profile(text, language="")  -> LexicalProfile: words, sentences, every marker hit with its exact span (lexicon
                                 families of lexicon/en.py and it.py), emotive words with valence, euphemisms and
                                 dysphemisms, agentless passives, nominalisations, numbers without a base,
                                 relative risks, direct quotations (attributed or not), scare quotes, repeated
                                 phrases, exclamations, all-caps words, instructions aimed at an AI analyser
  The per-100-words rates, the emotional / rational estimate and the pronoun polarisation are properties.

Pure and fast (regex on a length-preserving fold): a 10,000-word text takes a few tens of milliseconds.
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field

from engine.domains.humanities.argus import injection
from engine.domains.humanities.argus.lexicon import detect_language, fold, matchers

WORD = re.compile(r"[^\W\d_]+(?:['’][^\W\d_]+)?", re.UNICODE)
SENTENCE_END = re.compile(r"(?<=[.!?…])[\"”»')\]]*\s+|\n\s*\n")
CAPS_WORD = re.compile(r"(?<![\w])[A-ZÀ-Ý]{4,}(?![\w])")
EXCLAMATION = re.compile(r"!+")
QUOTATION = re.compile(r"[\"“«]([^\"“”«»\n]{2,400})[\"”»]")
PERCENT = re.compile(r"(?<![\w.,])\d+(?:[.,]\d+)?\s?(?:%|per ?cent\b|percent\b|per cento\b)", re.IGNORECASE)
BIG_NUMBER = re.compile(r"(?<![\w.,])\d+(?:[.,]\d+)*\s(?:thousand|million|billion|mila|milioni|miliardi)\b",
                        re.IGNORECASE)
RELATIVE_RISK = re.compile(r"\b(?:doubles?|doubled|triples?|tripled|twice as (?:likely|many|much)|"
                           r"\d+ times (?:more|higher|as likely)|raddoppia(?:to|no)?|triplica(?:to|no)?|"
                           r"(?:il )?doppio delle probabilita|\d+ volte (?:piu|maggiore))\b")
# A number's base or comparison in its sentence ("9 su 24", "out of", "compared with", "per 100,000", "than", a year)
BASE_CUES = re.compile(r"\b(?:su \d|ogni \d|per (?:\d|cento abitanti|mille)|out of|of (?:the )?\d|among \d|compared|"
                       r"than|rispetto (?:a|al|alla|ai|agli|alle)|in confronto|contro (?:il|lo|la|l')?\s?\d|"
                       r"(?:dal|nel|from|in|since) (?:19|20)\d\d|di cui|of which|tra il|between \d|from \d[\d.,]* to|da \d[\d.,]* a|against|contro (?:una |la |il )?media|"
                       r"(?:meno|piu) del|less than|average|media)\b")
# What follows a percentage and gives its base ("38 percent of the total", "il 22 per cento dei lavoratori")
BASE_AFTER = re.compile(r"^\s*(?:of|of the|of all|among|dei|degli|delle|del|della|dello|di|tra|in piu|in meno)\b")
# An institutional source named in the sentence even in lower case ("the national health institute's survey")
INSTITUTION = re.compile(r"\b(?:institute|agency|ministry|office|authority|survey|census|istituto|agenzia|ministero|"
                         r"ufficio|indagine|azienda|stazione|service|servizio|observatory|osservatorio|universit\w+)\b")
# A NAMED source in its sentence: a capitalised name after "according to / secondo", an institute, a report, data
NAMED_SOURCE = re.compile(r"(?:\b(?i:according to|secondo(?: (?:il|la|lo|l'|i|gli|le))?|stando a|riferisce|reports?|"
                          r"said|ha detto|ha dichiarato)\s+(?i:the |il |la |l')?[A-ZÀ-Ý][\w'’.-]+|"
                          r"\b(?:Istat|Eurostat|ISTAT|OECD|OCSE|WHO|OMS|census|censimento)\b|"
                          r"\b(?i:rapporto|report|study|studio|survey|indagine|dati|data) (?i:\d{4}|del|della|dell'|of the|by|from)\s?[A-ZÀ-Ý(])")
SCARE_QUOTES = re.compile(r"\b(?:so-called|so called|cosiddett[oaie]|presunt[oaie])\s+[\"“«']")


@dataclass(frozen=True)
class Hit:
    family: str
    text: str
    start: int
    end: int
    note: str = ""


@dataclass
class LexicalProfile:
    language: str
    text: str
    words: int
    sentences: list[tuple[int, int]]
    hits: dict[str, list[Hit]] = field(default_factory=dict)
    emotive_positive: int = 0
    emotive_negative: int = 0
    exclamations: int = 0
    caps_words: int = 0
    attributed_quotes: int = 0
    unattributed_quotes: int = 0
    repeated: list[tuple[str, int, list[Hit]]] = field(default_factory=list)

    def count(self, family: str) -> int:
        return len(self.hits.get(family, ()))

    def per100(self, value: float) -> float:
        return round(100.0 * value / max(1, self.words), 2)

    def per100_floor(self, value: float) -> float:
        """Per 100 words, a short text counted as 100 words: two marks in 20 words are not a density of 10."""
        return round(100.0 * value / max(100, self.words), 2)

    @property
    def rates(self) -> dict[str, float]:
        return {family: self.per100(len(items)) for family, items in sorted(self.hits.items())}

    @property
    def emotive(self) -> int:
        return self.emotive_positive + self.emotive_negative

    @property
    def overtness(self) -> float:
        """0..1: exclamations + all-caps words + emotive words per 100 words, over 6 (scoring.py)."""
        return min(1.0, self.per100_floor(self.exclamations + self.caps_words + self.emotive) / 6.0)

    @property
    def lexical_intensity(self) -> float:
        """Loaded + absolutes + boosters + emotive punctuation per 100 words (at least 100), capped at 10 (scoring.py)."""
        raw = self.emotive + self.count("absolutes") + self.count("boosters") + self.exclamations + self.caps_words
        return min(10.0, self.per100_floor(raw))

    def emotional_rational(self) -> dict:
        """E / (E + R) with its parts (docs/ARGUS.md section 5); share None when neither side has a marker."""
        emotional = (self.emotive + self.count("fear") + self.count("dehumanising") + self.exclamations
                     + self.caps_words + 0.5 * self.count("intensifiers") + self.count("urgency")
                     + self.count("fear_target") + self.count("group_label") + self.count("glittering")
                     + self.count("us_them_contrast"))
        questions = [(a, b) for a, b in self.sentences if self.text[a:b + 1].rstrip().endswith("?")]
        causal = sum(1 for hit in self.hits.get("causal", []) if not any(a <= hit.start <= b for a, b in questions))
        # "secondo molti" is no source: each vague attribution cancels a neutral report verb
        reports = max(0, self.count("report_neutral") - self.count("vague_attribution"))
        rational = (causal + self.count("evidence") + self.count("concession")
                    + 0.5 * self.count("hedges") + self.attributed_quotes + 0.5 * reports)
        total = emotional + rational
        share = round(emotional / total, 2) if total else None
        return {"emotional_markers": round(emotional, 1), "rational_markers": round(rational, 1),
                "emotional_share": share, "label": _ratio_label(share)}

    def polarisation(self) -> dict:
        us, them = self.count("us"), self.count("them")
        index = round(2 * min(us, them) / (us + them), 2) if us + them else 0.0
        return {"us": us, "them": them, "us_per100": self.per100(us), "them_per100": self.per100(them),
                "balance_index": index}


def _ratio_label(share: float | None) -> str:
    if share is None:
        return "undetermined"
    return "mostly rational" if share < 0.35 else "balanced" if share <= 0.6 else "mostly emotional"


def sentences_of(text: str) -> list[tuple[int, int]]:
    spans, start = [], 0
    for match in SENTENCE_END.finditer(text):
        if text[start:match.start()].strip():
            spans.append((start, match.start()))
        start = match.end()
    if text[start:].strip():
        spans.append((start, len(text.rstrip())))
    return spans


def _find(pattern: re.Pattern | None, folded: str, text: str, family: str, note: str = "") -> list[Hit]:
    if pattern is None:
        return []
    return [Hit(family, text[m.start():m.end()], m.start(), m.end(), note) for m in pattern.finditer(folded)]


def _passives(folded: str, text: str, module) -> list[Hit]:
    """Passive clauses with no agent phrase in the next words of the same sentence."""
    if module.__name__.endswith(".it"):
        aux = "|".join(re.escape(item).replace(r"\ ", r"\s+") for item in module.PASSIVE_AUX)
        pattern = re.compile(rf"(?<![\w])(?:{aux})\s+(?:\w+mente\s+)?(\w{{2,}}(?:at|ut|it|ess|es|ott|ist|ers|olt|ent|ort|est)[oaie])\b")
        agent = re.compile(r"^[^.;!?]{0,60}?\b(?:" + "|".join(module.PREP_AGENT) + r")\b")
    else:
        aux = "|".join(re.escape(item).replace(r"\ ", r"\s+") for item in module.PASSIVE_AUX)
        irregular = "|".join(module.IRREGULAR_PARTICIPLES)
        pattern = re.compile(rf"(?<![\w])(?:{aux})\s+(?:\w+ly\s+)?(\w{{3,}}ed|{irregular})\b")
        agent = re.compile(r"^[^.;!?]{0,60}?\bby\b")
    hits = []
    for match in pattern.finditer(folded):
        if not agent.search(folded[match.end():match.end() + 80]):
            hits.append(Hit("agentless_passive", text[match.start():match.end()], match.start(), match.end()))
    return hits


def _nominalisations(folded: str, text: str, module) -> list[Hit]:
    stop = set(module.NOMINAL_STOP)
    suffixes = tuple(module.NOMINAL_SUFFIXES)
    hits = []
    for match in WORD.finditer(folded):
        word = match.group(0)
        if len(word) >= 8 and word.endswith(suffixes) and word not in stop and word.rstrip("s") not in stop:
            hits.append(Hit("nominalisation", text[match.start():match.end()], match.start(), match.end()))
    return hits


def _numbers(folded: str, text: str, sentences: list[tuple[int, int]],
             vague_attribution: re.Pattern | None = None) -> tuple[list[Hit], list[Hit]]:
    """Numbers with no base / comparison / source in their sentence, and relative risks with no absolute figure."""
    bare, relative = [], []
    for start, end in sentences:
        sentence = folded[start:end]
        vague = vague_attribution is not None and vague_attribution.search(sentence)
        sourced = (BASE_CUES.search(sentence) or NAMED_SOURCE.search(text[start:end])
                   or INSTITUTION.search(sentence)) and not vague
        for pattern in (PERCENT,):                # amounts of money are not statistics that need a base
            for match in pattern.finditer(sentence):
                if not sourced and (vague or not BASE_AFTER.match(sentence[match.end():])):
                    bare.append(Hit("statistic_without_base", text[start + match.start():start + match.end()],
                                    start + match.start(), start + match.end()))
        for match in RELATIVE_RISK.finditer(sentence):
            if not PERCENT.search(sentence):
                relative.append(Hit("relative_risk_only", text[start + match.start():start + match.end()],
                                    start + match.start(), start + match.end()))
    return bare, relative


def _quotations(text: str, folded: str, report: re.Pattern | None) -> tuple[int, int, list[Hit]]:
    attributed = unattributed = 0
    scare = [Hit("scare_quotes", text[m.start():m.end()], m.start(), m.end()) for m in SCARE_QUOTES.finditer(folded)]
    for match in QUOTATION.finditer(text):
        window = folded[max(0, match.start() - 80):match.end() + 80]
        if report is not None and report.search(window) or ":" in folded[max(0, match.start() - 3):match.start()]:
            attributed += 1
        elif len(match.group(1).split()) <= 3:
            scare.append(Hit("scare_quotes", match.group(0), match.start(), match.end(), "short unattributed"))
            unattributed += 1
        else:
            unattributed += 1
    return attributed, unattributed, scare


def _repeated(folded: str, text: str, stopwords: set[str]) -> list[tuple[str, int, list[Hit]]]:
    """Phrases of three words (two of them content words) said three times or more."""
    tokens = [(m.group(0), m.start(), m.end()) for m in WORD.finditer(folded)]
    grams: dict[str, list[Hit]] = defaultdict(list)
    for index in range(len(tokens) - 2):
        three = tokens[index:index + 3]
        words = [item[0] for item in three]
        if sum(1 for word in words if word not in stopwords and len(word) > 2) < 2:
            continue
        grams[" ".join(words)].append(Hit("repetition", text[three[0][1]:three[2][2]], three[0][1], three[2][2]))
    found = sorted(((phrase, len(hits), hits) for phrase, hits in grams.items() if len(hits) >= 3),
                   key=lambda item: -item[1])
    kept: list[tuple[str, int, list[Hit]]] = []
    for phrase, count, hits in found:                         # "a b c" and "b c d" of one slogan: keep one
        if not any(set(phrase.split()) & set(other.split()) and abs(count - n) <= 1 for other, n, _ in kept):
            kept.append((phrase, count, hits))
    return kept[:8]


def profile(text: str, language: str = "") -> LexicalProfile:
    """The deterministic profile of `text` (language "" = detected, "it" or "en")."""
    text = text or ""
    language = language if language in ("it", "en") else detect_language(text)
    table = matchers(language)
    folded = fold(text)
    sentences = sentences_of(text)
    result = LexicalProfile(language, text, len(WORD.findall(text)), sentences)
    hits: dict[str, list[Hit]] = {}
    for family, pattern in table.markers.items():
        if found := _find(pattern, folded, text, family):
            hits[family] = found
    emotive = _find(table.emotive, folded, text, "emotive")
    for hit in emotive:
        if table.emotive_valence.get(fold(" ".join(hit.text.split())), -1) > 0:
            result.emotive_positive += 1
        else:
            result.emotive_negative += 1
    extra = {"emotive": emotive, "euphemism": _find(table.euphemisms, folded, text, "euphemism"),
             "dysphemism": _find(table.dysphemisms, folded, text, "dysphemism"),
             "agentless_passive": _passives(folded, text, table.module),
             "nominalisation": _nominalisations(folded, text, table.module),
             "analyser_injection": injection.find(text)}
    extra["statistic_without_base"], extra["relative_risk_only"] = _numbers(folded, text, sentences,
                                                                            table.markers.get("vague_attribution"))
    result.attributed_quotes, result.unattributed_quotes, extra["scare_quotes"] = _quotations(
        text, folded, table.markers.get("report_neutral"))
    hits.update({family: items for family, items in extra.items() if items})
    result.hits = hits
    result.exclamations = len(EXCLAMATION.findall(text))
    result.caps_words = len([m for m in CAPS_WORD.finditer(text) if m.group(0) not in ACRONYM_OK])
    result.repeated = _repeated(folded, text, set(table.module.STOPWORDS))
    return result


# All-caps words that are ordinary acronyms, not shouting
ACRONYM_OK = frozenset({"NATO", "ISTAT", "COVID", "UNESCO", "UNICEF", "FIFA", "UEFA", "NASA", "OECD", "OCSE",
                        "IRPEF", "INPS", "INAIL", "ANSA", "RAI", "USA", "EU", "UE", "GDPR", "HTML", "IPCC",
                        "WHO", "OMS", "CERN", "FBI", "CIA", "NHS", "BBC", "CNN", "IMF", "FMI", "ONU"})


def top_terms(text: str, language: str, limit: int = 0) -> Counter:
    """Content-word counts of the text (compare.py's salience); limit > 0 keeps the most common."""
    stop = set(matchers(language).module.STOPWORDS)
    counts = Counter(word for word in WORD.findall(fold(text)) if len(word) > 3 and word not in stop)
    return Counter(dict(counts.most_common(limit))) if limit else counts
