"""
The values every layer of Argus passes on: a Quote (an exact span of the source text) and a Finding (a technique of
the catalogue with its evidence). Offsets are always character offsets in the ORIGINAL text, computed by code.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from engine.domains.humanities.argus.taxonomy import CATALOGUE

LEGITIMACY = ("legitimate", "questionable", "manipulative")
LEGITIMACY_WEIGHT = {"legitimate": 0.1, "questionable": 0.5, "manipulative": 1.0}
EXACT, NORMALISED, LEXICAL = "exact", "normalised", "lexical"


@dataclass
class Quote:
    text: str
    start: int
    end: int
    match: str = EXACT              # exact | normalised (whitespace / quote marks / case) | lexical (found by rules)

    def to_dict(self) -> dict:
        return {"text": self.text, "start": self.start, "end": self.end}


@dataclass
class Finding:
    technique: str                                  # a CATALOGUE id
    confidence: float
    quotes: list[Quote]
    explanation: str = ""
    legitimacy: str = "questionable"
    benign_reading: str = ""
    source: str = "model"                           # model | lexical
    chunk: int = -1
    verdict: str = "kept"                           # kept | downgraded (sceptic pass or a normalised quote)
    alternatives: list[str] = field(default_factory=list)
    backed: bool = False                            # the rules and the model found it independently
    argument: dict = field(default_factory=dict)    # the argument pass: {conclusion, premises, inference, form, failed_check}

    @property
    def entry(self):
        return CATALOGUE[self.technique]

    @property
    def family(self) -> str:
        return self.entry.family

    def key(self) -> tuple:
        """Same technique on overlapping text = the same finding (chunk overlaps, lexical + model)."""
        first = self.quotes[0] if self.quotes else Quote("", -1, -1)
        return self.technique, first.start // 40

    def to_dict(self, language: str = "en") -> dict:
        entry = self.entry
        data = {"id": self.technique, "technique": entry.label(language), "category": entry.family,
                "confidence": round(float(self.confidence), 2),
                "confidence_level": "high" if self.confidence >= 0.7 else "medium" if self.confidence >= 0.45 else "low",
                "legitimacy": self.legitimacy,
                "quotes": [quote.to_dict() for quote in self.quotes], "explanation": self.explanation,
                "benign_reading": self.benign_reading, "source": self.source, "verdict": self.verdict,
                "backed": self.backed}
        if self.alternatives:
            data["alternatives"] = list(self.alternatives)
        if entry.questions:
            data["critical_questions"] = list(entry.questions)
        if self.argument:
            data["argument"] = dict(self.argument)
        return data


def clamp(value, low: float = 0.0, high: float = 1.0, default: float = 0.5) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    return max(low, min(high, number))


def _overlap(a: Finding, b: Finding, slack: int = 20) -> bool:
    """Two findings of one technique on the same words (any quote of one overlaps, or nearly, a quote of the other)."""
    return a.technique == b.technique and any(qa.start < qb.end + slack and qb.start < qa.end + slack
                                              for qa in a.quotes for qb in b.quotes)


def merge(findings: list[Finding]) -> list[Finding]:
    """One finding per technique and passage: the most confident kept, the others' quotes added (no duplicates); a
    passage found by the rules AND the model is `backed` (+0.05 confidence). In text order."""
    kept: list[Finding] = []
    for finding in findings:
        held = next((item for item in kept if _overlap(item, finding)), None)
        if held is None:
            kept.append(finding)
            continue
        winner, other = (finding, held) if finding.confidence > held.confidence else (held, finding)
        spans = {(quote.start, quote.end) for quote in winner.quotes}
        winner.quotes += [quote for quote in other.quotes if (quote.start, quote.end) not in spans]
        winner.backed = winner.backed or other.backed
        if other.source != winner.source:
            winner.source = "model"
            winner.confidence = clamp(winner.confidence + 0.05)          # rules and model agree
            winner.backed = True
        kept[kept.index(held)] = winner
    return sorted(kept, key=lambda item: (item.quotes[0].start if item.quotes else 0, item.technique))


def budget(findings: list[Finding], words: int, per_100_words: float) -> tuple[list[Finding], list[Finding]]:
    """(counted, held back). The findings the rules back and the rules' own are all counted; of those the model alone
    found, at most per_100_words per 100 words (at least one), the most confident first. The rest is held back as
    possible signals: on the 2026-11-20 night run a model-only finding was right about 1 time in 3 (under-estimation)."""
    if per_100_words <= 0:
        return list(findings), []
    alone = sorted((item for item in findings if item.source == "model" and not item.backed),
                   key=lambda item: (-float(item.confidence), item.technique))
    room = max(1, int(per_100_words * words / 100 + 0.5))
    held = {id(item) for item in alone[room:]}
    return ([item for item in findings if id(item) not in held], [item for item in findings if id(item) in held])
