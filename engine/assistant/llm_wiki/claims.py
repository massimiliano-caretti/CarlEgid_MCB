"""
The claims a page states that the check can compare without a model: (subject, attribute, value) triples.

Two kinds, both deterministic:
  facts   the `## Facts` section of the conventions (SCHEMA.md rule 4): `- attribute: value` about the page's own
          subject, or `- [[Subject]] attribute: value` about another one
  prose   a sentence naming one subject (one [[link]], or none on an entity / concept page: the page's own subject)
          with a dated or counted verb (born, died, founded, published, population... in the interface languages
          the vocabulary below covers) and a year or a number
Two values of one (subject, attribute) disagree when both are dates whose years differ (1809 vs 1809-02-12 agree),
both numbers more than 1% apart, or two texts that differ once case and punctuation are dropped.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from engine.assistant.llm_wiki.pages import LINK, Record, slug_of

FACTS_HEADING = re.compile(r"^#{2,4}\s*(facts|fatti|faits|hechos|fakten|fatos|факты|事实|事実)\s*$",
                           re.IGNORECASE | re.MULTILINE)
FACT_LINE = re.compile(r"^\s*[-*]\s+(?:\[\[([^\]|#]+)(?:[|#][^\]]*)?\]\]\s+)?([^:\n]{1,60}):\s*(.+?)\s*$")
HEADING = re.compile(r"^#{1,6}\s", re.MULTILINE)
SENTENCE = re.compile(r"(?<=[.!?;])\s+|\n+")
YEAR = re.compile(r"\b(1[0-9]{3}|20[0-9]{2})(?:-(\d{2})(?:-(\d{2}))?)?\b")
NUMBER = re.compile(r"(\d+(?:[.,]\d+)*)\s*(million|milioni|millions|millones|millionen|milhões|billion|miliardi|"
                    r"thousand|mila)?", re.IGNORECASE)
SCALE = {"million": 1e6, "milioni": 1e6, "millions": 1e6, "millones": 1e6, "millionen": 1e6, "milhões": 1e6,
         "billion": 1e9, "miliardi": 1e9, "thousand": 1e3, "mila": 1e3}
# The verbs and nouns of a dated or counted claim -> its attribute (stems, lower case)
PROSE_ATTRIBUTES = (
    (re.compile(r"\b(born|nato|nata|née?|nacid[oa]|geboren|nascid[oa])\b"), "born", "date"),
    (re.compile(r"\b(died|morto|morta|mort|murió|gestorben|morreu)\b"), "died", "date"),
    (re.compile(r"\b(founded|established|fondat[oa]|fondée?|fundad[oa]|gegründet)\b"), "founded", "date"),
    (re.compile(r"\b(published|pubblicat[oa]|publiée?|publicad[oa]|veröffentlicht)\b"), "published", "date"),
    (re.compile(r"\b(released|uscit[oa])\b"), "released", "date"),
    (re.compile(r"\b(population|abitanti|habitants|habitantes|einwohner)\b"), "population", "number"),
)
TOLERANCE = 0.01


@dataclass(frozen=True)
class Claim:
    page: str
    subject: str
    attribute: str
    value: str
    line: str


# --------------------------------------------------------------------------- #
# Reading the claims of a page
# --------------------------------------------------------------------------- #

def _facts_section(body: str) -> str:
    found = FACTS_HEADING.search(body)
    if not found:
        return ""
    rest = body[found.end():]
    following = HEADING.search(rest)
    return rest[:following.start()] if following else rest


def facts(record: Record) -> list[Claim]:
    claims = []
    for line in _facts_section(record.body).splitlines():
        match = FACT_LINE.match(line)
        if match:
            subject = slug_of(match.group(1)) if match.group(1) else record.slug
            attribute = slug_of(match.group(2))
            if subject and attribute:
                claims.append(Claim(record.slug, subject, attribute, match.group(3), line.strip()))
    return claims


def prose(record: Record) -> list[Claim]:
    own = str(record.meta.get("kind") or "") in ("entity", "concept")
    body = record.body
    section = _facts_section(body)
    if section:
        body = body.replace(section, "")
    claims = []
    for sentence in SENTENCE.split(body):
        if len(sentence) > 400 or not (YEAR.search(sentence) or any(ch.isdigit() for ch in sentence)):
            continue
        subjects = list(dict.fromkeys(slug_of(name) for name in LINK.findall(sentence)))
        subject = subjects[0] if len(subjects) == 1 else record.slug if not subjects and own else ""
        if not subject:
            continue
        lowered = sentence.lower()
        for pattern, attribute, kind in PROSE_ATTRIBUTES:
            if pattern.search(lowered):
                value = _first_value(LINK.sub(" ", sentence), kind)
                if value:
                    claims.append(Claim(record.slug, subject, attribute, value, sentence.strip()))
    return claims


def claims_of(record: Record) -> list[Claim]:
    return facts(record) + prose(record)


def _first_value(text: str, kind: str) -> str:
    if kind == "date":
        match = YEAR.search(text)
        return match.group(0) if match else ""
    for match in NUMBER.finditer(text):
        if not YEAR.fullmatch(match.group(1)) or match.group(2):
            return match.group(0).strip()
    return ""


# --------------------------------------------------------------------------- #
# Comparing two values
# --------------------------------------------------------------------------- #

def _number(value: str) -> float | None:
    match = NUMBER.search(value)
    if not match:
        return None
    digits = match.group(1)
    if "," in digits and "." in digits:
        digits = digits.replace(",", "") if digits.rfind(".") > digits.rfind(",") else digits.replace(".", "").replace(",", ".")
    elif re.fullmatch(r"\d{1,3}(?:[.,]\d{3})+", digits):
        digits = digits.replace(",", "").replace(".", "")          # 2,800,000 / 2.800.000: thousands separators
    else:
        digits = digits.replace(",", ".")
    try:
        number = float(digits)
    except ValueError:
        return None
    return number * SCALE.get((match.group(2) or "").lower(), 1.0)


def _plain(value: str) -> str:
    return re.sub(r"[\W_]+", " ", value.casefold()).strip()


def disagree(first: str, second: str) -> bool:
    """True when two values of one attribute cannot both be right (see the module docstring)."""
    year_a, year_b = YEAR.fullmatch(first.strip()), YEAR.fullmatch(second.strip())
    if year_a and year_b:
        return not (year_a.group(0).startswith(year_b.group(0)) or year_b.group(0).startswith(year_a.group(0)))
    number_a, number_b = _number(first), _number(second)
    if number_a is not None and number_b is not None:
        largest = max(abs(number_a), abs(number_b)) or 1.0
        return abs(number_a - number_b) / largest > TOLERANCE
    return _plain(first) != _plain(second)


def contradictions(claims: list[Claim]) -> list[tuple[Claim, Claim]]:
    """Pairs of claims of DIFFERENT pages on one (subject, attribute) that disagree; one pair per page couple."""
    grouped: dict[tuple[str, str], list[Claim]] = {}
    for claim in claims:
        grouped.setdefault((claim.subject, claim.attribute), []).append(claim)
    found, seen = [], set()
    for group in grouped.values():
        for index, first in enumerate(group):
            for second in group[index + 1:]:
                key = (first.subject, first.attribute, *sorted((first.page, second.page)))
                if first.page != second.page and key not in seen and disagree(first.value, second.value):
                    seen.add(key)
                    found.append((first, second))
    return found
