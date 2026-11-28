"""
Deterministic guards on the model's findings, applied after the merge with the rules and before the budget
(pipeline.settle). A guarded finding is never dropped: it is held back as a possible signal (shown, not scored).

  surface(found)            argus.surface_guard: a SURFACE marker (loaded wording, modality, passives,
                            nominalisations, boosters...) that only the model saw and no rule backs. These are words
                            the rule layer measures itself; on the night run of 2026-11-20 the model "found" them in
                            casual posts with no fallacy (an attendance sheet read as an agentless passive, "I don't
                            work there anymore" as a bare assertion), and on the own corpus they were most of its
                            false positives.
  mention(found, text)      argus.mention_guard: the use / mention distinction (Quine 1940; Cappelen & Lepore 2007):
                            a text that NAMES a technique near the quote ("that is circular reasoning", "è un uomo di
                            paglia") is talking about it, analysing or rebutting, not using it; MAFALDA's control
                            posts did exactly that.
"""

from __future__ import annotations

import re
from functools import cache

from engine.domains.humanities.argus.findings import Finding
from engine.domains.humanities.argus.lexicon import fold
from engine.domains.humanities.argus.taxonomy import ALIASES, CATALOGUE

SURFACE = frozenset({"euphemism", "weasel_words", "dysphemism", "absolute_language", "deontic_pressure",
                     "emotive_intensifier", "agentless_passive", "nominalisation", "monoglossic_assertion",
                     "booster_certainty", "engagement_marker", "scare_quotes"})
NEAR = 200                       # characters around the quote searched for the technique's name
# words that name a fallacy or technique in general (the text discusses reasoning itself)
META = ("fallacy", "fallacies", "fallacious", "logical error", "fallacia", "fallacie", "errore logico",
        "tautolog", "circular reasoning", "circular argument", "ragionamento circolare", "strawman", "straw man",
        "uomo di paglia", "ad hominem",
        "whataboutism", "benaltrismo", "slippery slope", "china scivolosa", "false dilemma", "falso dilemma",
        "red herring", "aringa rossa", "cherry pick", "begging the question", "petizione di principio",
        "propaganda technique", "tecnica di propaganda")    # never bare "appeal to" / "circular": ordinary words


def _names(technique: str) -> list[str]:
    entry = CATALOGUE[technique]
    names = {fold(entry.en), fold(entry.it), technique.replace("_", " ")}
    names |= {alias.replace("_", " ") for alias, target in ALIASES.items() if target == technique}
    return [name for name in names if len(name) >= 6]


@cache
def _pattern(technique: str) -> re.Pattern:
    words = [re.escape(name) for name in _names(technique)] + [re.escape(word) for word in META]
    return re.compile(r"(?:" + "|".join(sorted(set(words), key=len, reverse=True)) + r")")


def surface(found: list[Finding]) -> tuple[list[Finding], list[Finding]]:
    """(kept, held): model-only, unbacked surface markers are held."""
    held = [item for item in found if item.source == "model" and not item.backed and item.technique in SURFACE]
    ids = {id(item) for item in held}
    return [item for item in found if id(item) not in ids], held


def mention(found: list[Finding], text: str) -> tuple[list[Finding], list[Finding]]:
    """(kept, held): model findings whose technique (or reasoning itself) is named near their quote."""
    folded = fold(text or "")
    held = []
    for item in found:
        if item.source != "model" or not item.quotes or item.technique == "analyser_injection":
            continue
        quote = item.quotes[0]
        window = folded[max(0, quote.start - NEAR):quote.end + NEAR]
        if _pattern(item.technique).search(window):
            held.append(item)
    ids = {id(item) for item in held}
    return [item for item in found if id(item) not in ids], held
