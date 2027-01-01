"""
Headline / title variants measured side by side (the variants are written by the model or the user; this module only
measures them, so an A/B choice rests on counted facts, never on an invented click-through rate).

Per variant: characters and words; whether it fits the length limit (default 60 characters, the length search engines
show in full; `limit` changes it, e.g. a print column); the keyword present and how early (characters before it);
a number, a question, a colon / dash structure; words in capitals; clickbait phrases ("you won't believe",
"non crederai", "shocking", "incredibile"...); exclamation marks; for news / crime reporting, wording that presumes
guilt before a verdict ("killer", "assassino", "mostro", "colpevole"... — presumption of innocence: write "accused" /
"indagato", "suspect" / "presunto") and labels that identify minors or victims ("baby killer", "the raped girl");
and near duplicates among the variants (word overlap, Jaccard >= 0.8).
The order returned is: fewest warnings, then fitting the limit, then the keyword earliest, then shorter — a
rule-based sort, stated as such; the real A/B result needs real readers.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from engine.domains.arts.writing.text import words

DEFAULT_LIMIT = 60
CLICKBAIT = ("you won't believe", "won't believe", "shocking", "this is why", "what happened next", "will blow your mind",
             "you need to know", "non crederai", "incredibile", "shock", "ecco perché", "ecco cosa", "da non credere",
             "lascia senza parole", "clamoroso", "sconvolgente")
GUILT = ("killer", "assassino", "assassina", "mostro", "colpevole", "murderer", "monster", "guilty", "criminale",
         "pedofilo", "stupratore", "rapist", "ladro", "thief")
IDENTIFYING = ("baby killer", "baby-killer", "la ragazza violentata", "the raped girl", "il bambino abusato",
               "the abused child", "baby rapinatore", "baby gang")


@dataclass
class HeadlineReport:
    text: str
    characters: int
    words: int
    fits_limit: bool
    keyword_at: int | None
    has_number: bool
    is_question: bool
    capital_words: int
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return dict(self.__dict__)


def _contains(text: str, phrase: str) -> bool:
    return re.search(rf"(?<![\w]){re.escape(phrase)}(?![\w])", text, re.IGNORECASE) is not None


def measure(text: str, keyword: str = "", limit: int = DEFAULT_LIMIT, news: bool = False) -> HeadlineReport:
    text = " ".join(str(text).split())
    tokens = words(text)
    position = text.lower().find(keyword.lower()) if keyword else -1
    report = HeadlineReport(
        text=text, characters=len(text), words=len(tokens), fits_limit=len(text) <= limit,
        keyword_at=position if position >= 0 else None, has_number=bool(re.search(r"\d", text)),
        is_question=text.rstrip().endswith("?"),
        capital_words=sum(1 for token in tokens if len(token) > 2 and token.isupper()))
    if not report.fits_limit:
        report.warnings.append(f"{len(text)} characters: over the limit of {limit}")
    if keyword and position < 0:
        report.warnings.append(f'keyword "{keyword}" missing')
    if report.capital_words:
        report.warnings.append(f"{report.capital_words} word(s) in capitals")
    if text.count("!") > 0:
        report.warnings.append("exclamation mark")
    for phrase in CLICKBAIT:
        if _contains(text, phrase):
            report.warnings.append(f'clickbait wording: "{phrase}"')
    if news:
        for word in GUILT:
            if _contains(text, word):
                report.warnings.append(f'"{word}" presumes guilt: before a final verdict use "accused" / "suspect" / '
                                       '"indagato" / "presunto" (presumption of innocence)')
        for phrase in IDENTIFYING:
            if _contains(text, phrase):
                report.warnings.append(f'"{phrase}" labels a minor or a victim (Carta di Treviso / victims\' dignity)')
    return report


def _jaccard(a: str, b: str) -> float:
    first, second = {w.lower() for w in words(a)}, {w.lower() for w in words(b)}
    return len(first & second) / len(first | second) if first | second else 0.0


def compare(variants: list[str], keyword: str = "", limit: int = DEFAULT_LIMIT, news: bool = False) -> dict:
    reports = [measure(variant, keyword, limit, news) for variant in variants if str(variant).strip()]
    if not reports:
        raise ValueError("give at least one headline variant")
    for i, first in enumerate(reports):
        for second in reports[i + 1:]:
            if _jaccard(first.text, second.text) >= 0.8:
                second.warnings.append(f'nearly the same words as "{first.text}": not a real A/B alternative')
    ranked = sorted(reports, key=lambda r: (len(r.warnings), not r.fits_limit,
                                             r.keyword_at if r.keyword_at is not None else 10**6, r.characters))
    return {"limit": limit, "keyword": keyword, "ranking_rule": "fewest warnings, fits the limit, keyword earliest, "
            "shorter (rule-based, not a prediction of clicks)", "variants": [r.to_dict() for r in ranked]}
