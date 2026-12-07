"""
Uncertain facts stay uncertain (live 2026-11-01: locate_me said "Italy (country reliable; city UNCERTAIN: the IP sources
indicate different places, e.g. Rome, Livorno)" and the answer said "Mi trovo a Roma, Italia").

A result of the turn, or the Space orientation note, marks the city UNCERTAIN, and the answer states one of its cities
as where it is, with no hedge in the sentence and without the person having named it: one rewrite naming it, then the
code puts the country in its place ("Mi trovo in Italia"). A deterministic check on the answer, no model call.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from engine.memory.where_now import words_of

UNCERTAIN = re.compile(r"(?P<country>[^\n:(]{2,40}?) \(country reliable; city UNCERTAIN: [^)\n]*?e\.g\. "
                       r"(?P<cities>[^)\n]*)\)")
LIKELY = re.compile(r"Most likely city: (?P<city>[^\n(]+?) \(not confirmed\)")
PARTS = re.compile(r"((?<=[.!?])\s+|\n+)")
NOTE = ('[Uncertain fact] Only the country is reliable ({country}); the city is UNCERTAIN, and your answer states '
        '"{city}" as a fact. Write the answer again: say the country, and name a city only as a guess.')
# Multilingual data: how a place is said, the words that keep it a guess, cities with another name in Italian
LOCATIVE = r"(?:a|ad|in|at|near|around|vicino a|nei pressi di|dalle parti di|intorno a)"
HEDGE = re.compile(r"\?|(?<!\w)(?:forse|probabil\w*|presumibil\w*|non (?:è |sono )?(?:sicur|cert|confermat)\w*|"
                   r"incert\w*|approssimat\w*|credo|sembr\w*|stimat\w*|indic\w*|ipotes\w*|ip|maybe|perhaps|probably|"
                   r"possibly|likely|uncertain|not (?:sure|certain|confirmed)|seems?|might|estimated|suggests?|"
                   r"appears?)(?!\w)",
                   re.IGNORECASE)
ITALIAN_NAMES = {"Rome": "Roma", "Milan": "Milano", "Naples": "Napoli", "Florence": "Firenze", "Venice": "Venezia",
                 "Turin": "Torino", "Genoa": "Genova", "London": "Londra", "Paris": "Parigi", "Munich": "Monaco"}
IN_ITALIAN = {"Italy": "in Italia", "United Kingdom": "nel Regno Unito", "France": "in Francia",
              "Germany": "in Germania", "Spain": "in Spagna", "Switzerland": "in Svizzera", "Austria": "in Austria",
              "Netherlands": "nei Paesi Bassi"}


@dataclass(frozen=True)
class Stated:
    city: str
    country: str
    pattern: re.Pattern


def _pattern(city: str, country: str) -> re.Pattern:
    names = "|".join(re.escape(name) for name in filter(None, (city, ITALIAN_NAMES.get(city))))
    after = "|".join(re.escape(word) for word in words_of(country))
    return re.compile(rf"(?<!\w){LOCATIVE}\s+(?:{names})(?!\w)(?:,\s*(?:{after})(?!\w))?", re.IGNORECASE)


def _marked(loop: Any) -> list[tuple[str, str]]:
    """(city, country) of what this turn marks uncertain."""
    sources = [str(item) for item in getattr(loop, "tool_outputs", []) or []]
    sources.append(str(getattr(loop, "_turn_note", "") or ""))
    found = []
    for source in sources:
        for match in UNCERTAIN.finditer(source):
            cities = [city.strip() for city in match["cities"].split(",") if city.strip()]
            cities += [likely["city"].strip() for likely in LIKELY.finditer(source)]
            found += [(city, match["country"].strip()) for city in cities]
    return list(dict.fromkeys(found))


def _his_words(loop: Any) -> str:
    from engine.agents.loop.harness_announced import request_of

    turn = getattr(getattr(loop, "_ctx", None), "delegation", None)
    return "\n".join([request_of(loop), *(getattr(turn, "earlier", None) or [])]).lower()


def stated(loop: Any, text: str) -> list[Stated]:
    """The uncertain cities the answer states as a fact ([] = none, always in a coding or delegated run)."""
    config = getattr(loop, "_config", None)
    if not getattr(config, "stream_to_user", False) or getattr(config, "coding", True) or not text:
        return []
    marked = _marked(loop)
    if not marked:
        return []
    his = _his_words(loop)
    hits = []
    for city, country in marked:
        names = (city, ITALIAN_NAMES.get(city, city))
        pattern = _pattern(city, country)
        if any(name.lower() in his for name in names):
            continue                                     # he said it himself
        if any(pattern.search(part) and not HEDGE.search(part) for part in PARTS.split(text)):
            hits.append(Stated(city, country, pattern))
    return hits


def note(hits: list[Stated]) -> str:
    return NOTE.format(country=hits[0].country, city=hits[0].city)


def without_cities(loop: Any, text: str, hits: list[Stated]) -> str:
    """The answer with the country in place of each city stated as a fact."""
    italian = str(getattr(getattr(loop, "_ctx", None), "language", "") or "").startswith("it")
    parts = PARTS.split(text)
    for index, part in enumerate(parts):
        for hit in hits:
            if index % 2 == 0 and not HEDGE.search(part):
                place = IN_ITALIAN.get(hit.country, f"in {hit.country}") if italian else f"in {hit.country}"
                parts[index] = hit.pattern.sub(place, parts[index])
    return "".join(parts)


__all__ = ["note", "stated", "without_cities"]
