"""
Conflicting values in the retrieved excerpts (EV-5, EV26-09; knowledge.value_conflicts): two excerpts that give
different values for the same subject are named together, with their sources. Grounding compares an answer with the
excerpts; nothing compared the excerpts with each other.

  facts(text)          the values an excerpt states: a number with a unit, a currency or a percent (a bare number,
                       a year, a page number is no value), with its subject (the content words written just before it,
                       after the previous value of the sentence) and its period (a year, a quarter, a half, a month and
                       year, a fiscal year) as written in the same sentence
  compare(a, b)        how two facts of the same subject and kind of unit relate, after unit normalisation:
                         equivalent        the same value (1.5 km and 1,500 m; 12 million and 12,480,000: the less
                                           precise one's rounding is allowed)
                         different_period  both name a period and the periods differ (2023 and 2024)
                         period_unclear    only one names a period: which one the other means cannot be told
                         different_date    neither names a period and the documents are dated differently (a newer
                                           report may update an older one: never called a conflict)
                         conflict          same period (or none, same or unknown document date), different values
  conflicts(hits)      the conflicts among the excerpts of a search (each pair once, the first MAX_SHOWN)
  note(found)          the lines shown after the excerpts: both values with their sources, unresolved. A conflict is
                       never resolved here: which one holds is for a source that says so, or for the user
  measure(cases)       the labelled fixtures (eval/value_conflicts/cases.jsonl) scored: conflicts found, false
                       conflicts (found where the label says none), missed ones
Different currencies, and units of different kinds, are never compared. A number whose separator is ambiguous
("1.500": one and a half, or fifteen hundred) is compared under both readings: a conflict only if neither agrees.
Deterministic, no model; loaded only when the switch is on and a search returned excerpts.
"""

from __future__ import annotations

import itertools
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

MAX_SHOWN = 3
MAX_FACTS_PER_EXCERPT = 40
MAX_TEXT = 4000                     # characters of one excerpt read
SUBJECT_WORDS = 4                   # content words before a value that name its subject
STEM = 5
EPSILON = 1e-9

# unit -> (kind, factor to the kind's base unit); temperatures are converted apart (an offset)
UNITS: dict[str, tuple[str, float]] = {
    **{u: ("length", f) for u, f in (("mm", 1e-3), ("cm", 1e-2), ("m", 1.0), ("km", 1e3),
                                     ("inch", 0.0254), ("inches", 0.0254), ("ft", 0.3048), ("feet", 0.3048),
                                     ("mile", 1609.344), ("miles", 1609.344), ("metres", 1.0),
                                     ("meters", 1.0), ("metri", 1.0), ("kilometres", 1e3), ("kilometers", 1e3),
                                     ("chilometri", 1e3))},
    **{u: ("mass", f) for u, f in (("mg", 1e-6), ("g", 1e-3), ("kg", 1.0), ("t", 1e3), ("tonne", 1e3),
                                   ("tonnes", 1e3), ("tons", 1e3), ("tonnellate", 1e3), ("lb", 0.45359237),
                                   ("lbs", 0.45359237), ("kilograms", 1.0), ("chili", 1.0), ("grams", 1e-3))},
    **{u: ("time", f) for u, f in (("ms", 1e-3), ("s", 1.0), ("sec", 1.0), ("seconds", 1.0), ("secondi", 1.0),
                                   ("min", 60.0), ("minutes", 60.0), ("minuti", 60.0), ("h", 3600.0),
                                   ("hours", 3600.0), ("ore", 3600.0), ("days", 86400.0), ("giorni", 86400.0))},
    **{u: ("volume", f) for u, f in (("ml", 1e-3), ("l", 1.0), ("litres", 1.0), ("liters", 1.0), ("litri", 1.0),
                                     ("m3", 1e3), ("m³", 1e3))},
    **{u: ("area", f) for u, f in (("m2", 1.0), ("m²", 1.0), ("km2", 1e6), ("km²", 1e6), ("ha", 1e4),
                                   ("hectares", 1e4), ("ettari", 1e4))},
    **{u: ("energy", f) for u, f in (("wh", 1.0), ("kwh", 1e3), ("mwh", 1e6), ("gwh", 1e9), ("j", 1 / 3600),
                                     ("kj", 1 / 3.6), ("mj", 1e3 / 3.6))},
    **{u: ("power", f) for u, f in (("w", 1.0), ("kw", 1e3), ("mw", 1e6), ("gw", 1e9))},
    **{u: ("data", f) for u, f in (("kb", 1e3), ("mb", 1e6), ("gb", 1e9), ("tb", 1e12))},
    **{u: ("speed", f) for u, f in (("km/h", 1 / 3.6), ("m/s", 1.0), ("mph", 0.44704))},
    **{u: ("percent", 1.0) for u in ("%", "percent", "per cent", "per cento", "pour cent", "prozent")},
}
TEMPERATURES = {"°c": "c", "°f": "f", "k": "k", "celsius": "c", "fahrenheit": "f"}
# counted things: the kind is the thing (1,200 employees and 1,350 employees are two counts of employees)
COUNTED = {"employees": "staff", "dipendenti": "staff", "staff": "staff", "people": "people", "persone": "people",
           "users": "users", "utenti": "users", "customers": "customers", "clienti": "customers",
           "patients": "patients", "pazienti": "patients", "students": "students", "studenti": "students",
           "members": "members", "membri": "members"}
CURRENCIES = {"€": "EUR", "eur": "EUR", "euro": "EUR", "euros": "EUR", "$": "USD", "usd": "USD", "dollars": "USD",
              "dollari": "USD", "sterline": "GBP",
              "£": "GBP", "gbp": "GBP", "chf": "CHF", "¥": "JPY", "jpy": "JPY"}
SCALES = {"k": 1e3, "thousand": 1e3, "mila": 1e3, "m": 1e6, "mn": 1e6, "mln": 1e6, "million": 1e6, "millions": 1e6,
          "milioni": 1e6, "milione": 1e6, "mio": 1e6, "bn": 1e9, "billion": 1e9, "billions": 1e9, "miliardi": 1e9,
          "miliardo": 1e9, "mrd": 1e9}

_NUMBER = r"(?<![\w.,])[-+]?\d+(?:[.,' ]\d{3})*(?:[.,]\d+)?(?![\d])"
_CURRENCY_BEFORE = r"(?P<cur>[€$£¥]|EUR|USD|GBP|CHF)\s?"
_SCALE = r"(?:\s?(?P<scale>" + "|".join(sorted(map(re.escape, SCALES), key=len, reverse=True)) + r")\.?(?![\w]))?"
_AFTER = "|".join(sorted(map(re.escape, [*UNITS, *TEMPERATURES, *COUNTED, *CURRENCIES]), key=len, reverse=True))
VALUE = re.compile(rf"(?:{_CURRENCY_BEFORE})?(?P<num>{_NUMBER}){_SCALE}"
                   rf"(?:\s?(?:(?:di|de)\s+)?(?P<unit>{_AFTER})(?![\w²³/]))?", re.IGNORECASE)
SENTENCE = re.compile(r"(?<=[.;!?])\s+(?=[A-Z0-9€$£])|\n+")
_Q = r"(?:Q[1-4]|H[12]|[1-4](?:st|nd|rd|th) quarter(?: of)?|(?:first|second|third|fourth) quarter(?: of)?|" \
     r"[1-4]° trimestre(?: del)?|(?:primo|secondo|terzo|quarto) trimestre(?: del)?)"
_MONTHS = ("january|february|march|april|may|june|july|august|september|october|november|december|gennaio|febbraio|"
           "marzo|aprile|maggio|giugno|luglio|agosto|settembre|ottobre|novembre|dicembre")
PERIOD = re.compile(rf"(?<![\w-])(?:(?P<q>{_Q})\s*(?P<qy>(?:19|20)\d\d)|(?:FY|AF|esercizio)\s?(?P<fy>(?:19|20)\d\d)"
                    rf"|(?P<m>{_MONTHS})\s+(?P<my>(?:19|20)\d\d)|(?P<y>(?:19|20)\d\d)(?:[/-](?P<y2>\d\d))?)(?![\w])",
                    re.IGNORECASE)
WORD = re.compile(r"[^\W\d_]{3,}", re.UNICODE)
STOP = frozenset("""
the was were is are has had have been be will would of in for at on to by from with and or as its their this that
these those total about around approximately approx some per than more less over under up down new old also which
while whereas reached reach amounted amount amounts stood stands rose fell grew increased decreased equal equals
il lo la le gli i di del della dei delle nel nella nei negli con per tra fra che è era sono erano ha hanno aveva
pari circa totale oltre meno più stato stata raggiunto raggiunta salito salita sceso scesa ammonta ammontava
der die das und von im ist war des les des du est était sont et pour avec los las el es fue son por con
year years anno anni quarter trimestre month mese
""".split())


@dataclass
class Fact:
    """One value an excerpt states."""
    hit: int                          # the excerpt's number (as the model sees it: [n])
    source: str                       # its file name
    date: str                         # the document's date ("" = unknown)
    subject: frozenset[str]           # stems of the content words naming it
    subject_text: str                 # those words as written
    kind: str                         # length | mass | ... | percent | currency:EUR | count:staff | temperature
    values: tuple[float, ...]         # in the kind's base unit (two readings when the separator is ambiguous)
    resolution: float                 # half the step of the last written digit, in the base unit
    period: str                       # the period written in the sentence, normalised ("" = none)
    raw: str                          # the value as written


@dataclass
class Conflict:
    first: Fact
    second: Fact
    outcome: str = "conflict"
    pairs: list = field(default_factory=list)


def _readings(number: str) -> tuple[list[float], int]:
    """The values a written number may mean and its decimals (of the first reading)."""
    text = number.replace(" ", "").replace("'", "")
    sign = -1.0 if text.startswith("-") else 1.0
    text = text.lstrip("+-")
    commas, dots = text.count(","), text.count(".")
    if commas and dots:                                   # the last separator is the decimal one
        decimal = "," if text.rfind(",") > text.rfind(".") else "."
        whole, _, part = text.replace("." if decimal == "," else ",", "").partition(decimal)
        return [sign * float(f"{whole}.{part}")], len(part)
    separator = "," if commas else "." if dots else ""
    if not separator:
        return [sign * float(text)], 0
    groups = text.split(separator)
    if len(groups) > 2:                                    # 1.500.000 / 1,500,000: thousands
        return [sign * float("".join(groups))], 0
    whole, part = groups
    decimal = [sign * float(f"{whole}.{part}")]
    if len(part) == 3:                                     # 1.500 / 1,500: both readings
        return decimal + [sign * float(whole + part)], 3
    return decimal, len(part)


def _stems(words: Iterable[str]) -> frozenset[str]:
    return frozenset(word.lower()[:STEM] for word in words)


def _period(sentence: str) -> str:
    found = []
    for match in PERIOD.finditer(sentence):
        if match.group("q"):
            quarter = re.sub(r"\D", "", match.group("q")) or str(
                ["first", "second", "third", "fourth", "primo", "secondo", "terzo", "quarto"].index(
                    match.group("q").split()[0].lower()) % 4 + 1)
            half = match.group("q").upper().startswith("H")
            found.append(f"{'H' if half else 'Q'}{quarter} {match.group('qy')}")
        elif match.group("fy"):
            found.append(f"FY {match.group('fy')}")
        elif match.group("m"):
            found.append(f"{match.group('m').lower()} {match.group('my')}")
        else:
            found.append(match.group("y") + (f"/{match.group('y2')}" if match.group("y2") else ""))
    return ", ".join(dict.fromkeys(found))


def _unit(currency: str, unit: str, scale: str) -> tuple[str, float, Any] | None:
    """(kind, factor, temperature scale or None) of a value; None for a bare number."""
    if currency or unit in CURRENCIES:
        return f"currency:{CURRENCIES.get((currency or unit).lower(), currency.upper())}", 1.0, None
    if scale == "m" and unit:
        return None                                        # "5 m km" is no value
    if unit in TEMPERATURES and not scale:
        return "temperature", 1.0, TEMPERATURES[unit]
    if unit in COUNTED:
        return f"count:{COUNTED[unit]}", 1.0, None
    return (UNITS[unit][0], UNITS[unit][1], None) if unit in UNITS else None


def _kelvin(value: float, scale: str) -> float:
    return value + 273.15 if scale == "c" else (value - 32) * 5 / 9 + 273.15 if scale == "f" else value


def _sentence_facts(sentence: str, hit: int, source: str, date: str) -> list[Fact]:
    periods = [(m.start(), m.end()) for m in PERIOD.finditer(sentence)]
    matches = [m for m in VALUE.finditer(sentence)
               if not any(a <= m.start("num") < b for a, b in periods)]       # a year is no value
    whole_period = _period(sentence)
    found, start = [], 0
    for i, match in enumerate(matches):
        currency, unit = match.group("cur") or "", (match.group("unit") or "").lower()
        scale_word = (match.group("scale") or "").lower()
        if scale_word == "m" and not currency and not unit:           # "5 m": metres, never a million
            scale_word, unit = "", "m"
        elif match.group("scale") == "K" and not currency and not unit:  # "293 K": kelvin, not a thousand
            scale_word, unit = "", "k"
        kind = _unit(currency, unit, scale_word)
        if kind is None:
            continue
        before = PERIOD.sub(" ", sentence[start:match.start()])
        words = [w for w in WORD.findall(before) if w.lower() not in STOP and w.lower() not in UNITS
                 and w.lower() not in COUNTED][-SUBJECT_WORDS:]
        following = matches[i + 1].start() if i + 1 < len(matches) else len(sentence)
        period = _period(sentence[start:following]) or ("" if "," in whole_period else whole_period)
        start = match.end()
        if not words:
            continue
        kind_name, factor, temperature = kind
        readings, decimals = _readings(match.group("num"))
        scale = SCALES.get(scale_word, 1.0)
        values = tuple(_kelvin(v * scale, temperature) if temperature else v * scale * factor for v in readings)
        resolution = 0.5 * 10 ** (-decimals) * scale * (1.0 if temperature else factor)
        found.append(Fact(hit, source, date, _stems(words), " ".join(words), kind_name, values, resolution, period,
                          match.group(0).strip().rstrip(".")))
    return found


def facts(text: str, hit: int = 0, source: str = "", date: str = "") -> list[Fact]:
    """The values the text states (see the module docstring)."""
    found: list[Fact] = []
    for sentence in SENTENCE.split((text or "")[:MAX_TEXT]):
        found += _sentence_facts(sentence, hit, source, date)
        if len(found) >= MAX_FACTS_PER_EXCERPT:
            return found[:MAX_FACTS_PER_EXCERPT]
    return found


def _same_value(a: Fact, b: Fact) -> bool:
    tolerance = max(a.resolution, b.resolution) + EPSILON * max(1.0, *map(abs, a.values + b.values))
    return any(abs(x - y) <= tolerance for x in a.values for y in b.values)


def compare(a: Fact, b: Fact) -> str:
    """equivalent | different_period | period_unclear | different_date | conflict (see the module docstring)."""
    if _same_value(a, b):
        return "equivalent"
    if a.period and b.period:
        return "conflict" if a.period == b.period else "different_period"
    if a.period or b.period:
        return "period_unclear"
    if a.date and b.date and a.date[:10] != b.date[:10]:
        return "different_date"
    return "conflict"


def outcomes(all_facts: list[Fact]) -> list[Conflict]:
    """Every pair of facts of different excerpts with the same subject and kind, with its outcome."""
    groups: dict[tuple, list[Fact]] = {}
    for fact in all_facts:
        groups.setdefault((fact.subject, fact.kind), []).append(fact)
    found: list[Conflict] = []
    for group in groups.values():
        for a, b in itertools.combinations(group, 2):
            if a.hit != b.hit:
                found.append(Conflict(a, b, compare(a, b)))
    return found


def _hit_facts(hits: list) -> list[Fact]:
    return [fact for number, hit in enumerate(hits, 1)
            for fact in facts(getattr(hit, "text", "") or "", number, Path(getattr(hit, "path", "") or "").name,
                              getattr(hit, "date", "") or "")]


def conflicts(hits: list) -> list[Conflict]:
    """The conflicts among a search's excerpts, one per subject and pair of excerpts, at most MAX_SHOWN."""
    seen: set[tuple] = set()
    found = []
    for item in outcomes(_hit_facts(hits)):
        key = (item.first.subject, item.first.kind, item.first.hit, item.second.hit)
        if item.outcome == "conflict" and key not in seen:
            seen.add(key)
            found.append(item)
    return found[:MAX_SHOWN]


def note(found: list[Conflict]) -> str:
    """The lines after the excerpts ("" = no conflict: the excerpts as before)."""
    if not found:
        return ""
    lines = ["Conflicting values in these excerpts (not resolved: give both with their sources, unless a source says "
             "which one holds):"]
    for item in found:
        a, b = item.first, item.second
        period = f" ({a.period})" if a.period else ""
        lines.append(f"- {a.subject_text}{period}: [{a.hit}] {a.source} says {a.raw}; [{b.hit}] {b.source} says {b.raw}")
    return "\n".join(lines)


def entries(found: list[Conflict]) -> list[dict]:
    """The conflicts as the evidence card shows them (engine/knowledge/evidence.py, interface evidence_card.js)."""
    return [{"subject": item.first.subject_text, "period": item.first.period,
             "first": {"n": item.first.hit, "name": item.first.source, "value": item.first.raw},
             "second": {"n": item.second.hit, "name": item.second.source, "value": item.second.raw}} for item in found]


def for_hits(hits: list) -> str:
    """The note of a search's excerpts (knowledge.value_conflicts on)."""
    return note(conflicts(hits)) if len(hits or []) >= 2 else ""


def measure(cases: Iterable[dict]) -> dict[str, Any]:
    """The labelled fixtures scored. A case: {"id", "excerpts": [{"text", "source", "date"}], "expected": an
    outcome of compare() or "none"}; its outcome is "conflict" when any pair conflicts, else the first other
    outcome found, else "none"."""
    counts = {"cases": 0, "right": 0, "conflicts_expected": 0, "conflicts_found": 0, "false_conflicts": 0,
              "missed_conflicts": 0, "wrong": []}
    for case in cases:
        excerpts = case.get("excerpts") or []
        all_facts = [fact for number, excerpt in enumerate(excerpts, 1)
                     for fact in facts(excerpt.get("text", ""), number, excerpt.get("source", f"doc{number}"),
                                       excerpt.get("date", ""))]
        found = [item.outcome for item in outcomes(all_facts)]
        outcome = "conflict" if "conflict" in found else (found[0] if found else "none")
        expected = case.get("expected", "none")
        counts["cases"] += 1
        counts["right"] += outcome == expected
        counts["conflicts_expected"] += expected == "conflict"
        counts["conflicts_found"] += outcome == "conflict"
        counts["false_conflicts"] += outcome == "conflict" and expected != "conflict"
        counts["missed_conflicts"] += expected == "conflict" and outcome != "conflict"
        if outcome != expected:
            counts["wrong"].append({"id": case.get("id"), "expected": expected, "found": outcome})
    return counts


__all__ = ["Conflict", "Fact", "compare", "conflicts", "entries", "facts", "for_hits", "measure", "note", "outcomes"]
