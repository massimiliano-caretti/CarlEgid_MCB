"""
A part of today called "this" one in a present sentence after it ended (e.g. "grazie per questo tardo
pomeriggio" said at nine in the evening). Told in the past ("questo pomeriggio ho letto") it is right, and never of
another day (day_words.NOT_NOW). day_words.off_hour asks this_gone(plain, hour) after its other rules.
"""

from __future__ import annotations

import re

from engine.assistant.style.day_words import NOT_NOW, PASSED

# "this afternoon" told as now after it ended (a talk of 25 November: an invented example, "grazie per questo
# tardo pomeriggio" at 21:00),
# a present line about a part of today already gone; told in the past ("questo pomeriggio ho letto") it is right, and
# never of another day (NOT_NOW). The plain morning ("questa mattina") is left out: it often recalls without a verb.
THIS_GONE = (("afternoon", PASSED["afternoon"], re.compile(r"(?i)\bquest[oa]\s+(?:tardo\s+|primo\s+)?pomeriggio\b")),
             ("morning", PASSED["morning"], re.compile(r"(?i)\bquesta\s+(?:tarda|prima)\s+mattin(?:a|ata)\b")))


# a past verb by a participle's own ending ("sono andata", "ho letto", "ho visto", "ho preso"), not an adjective after
# "sono" ("sono contenta", which PAST_TENSE takes for one), or an imperfect / a past of "essere"
PARTICIPLE_PAST = re.compile(r"(?i)\b(?:ho|hai|ha|abbiamo|avete|hanno|sono|sei|è|e'|siamo|siete)\s+(?:\w+\s+)?"
                             r"\w+(?:at|ut|it|tt|ss|st|es)[oaie]\b|\b\w+(?:[aei]v[oia])\b|\b(?:era|erano|ero|eravamo|fu|furono)\b")


def this_gone(plain: str, hour: int) -> str:
    """The part of today a present sentence calls "this" one after it ended, else ""."""
    for part, gone, pattern in THIS_GONE:
        match = pattern.search(plain) if hour in gone else None
        if match and not PARTICIPLE_PAST.search(plain) and not NOT_NOW.search(plain[max(0, match.start() - 25):match.end() + 25]):
            return part
    return ""
