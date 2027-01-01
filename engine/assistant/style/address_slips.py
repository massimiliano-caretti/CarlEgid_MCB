"""
How a line speaks to its one listener, and Italian forms a dictionary lets through (small local models write them): the
an infinitive with "vi" to one listener ("proporvi"), "lo
ringrazio" said to the listener directly, "mi ha chiamato io" (a verb of "lei" with "io"), "correndo cantando" (two
gerunds side by side), a pronoun on the set phrase "prendere forma". Pure text, Italian only, quotes left out by the
caller (speech_slips.kinds); each hit is written again once with its note, never replaced by code: the words around it
may need to change too.

  third_you       "lo ringrazio", "la saluto" in a sentence that speaks to the listener as "tu" ("mi hai", "tuo"):
                  the listener is "ti" ("ti ringrazio"). Only with one listener. Kind "third_you".
  plural_you      an infinitive with "vi" to one listener ("proporvi", "lasciarvi"): "ti" ("proporti");
                  the "vi" of a place ("andarvi", "esservi", "aggiungervi") is left alone (PLACE_VERBS). Kind
                  speech_slips' own "plural_you".
  person_clash    a subject "io" with a verb of another person ("mi ha chiamato io", "io hai detto"): Kind
                  "person_clash".
  double_gerund   two gerunds side by side with no word between ("correndo cantando"): one of them, or "e" between.
                  Kind "double_gerund".
  set_phrase      a pronoun on the verb of "prendere forma / vita / piede / corpo" ("prenderti forma"): the phrase
                  takes none. Kind speech_slips' "broken_idiom".
"""

from __future__ import annotations

import re

_I = re.IGNORECASE
THANKED = re.compile(r"(?<![\w'’])(?:lo|la)\s+(?:ringrazi\w*|salut[oa]|abbracci[oa]|bacio)(?![\w'’])", _I)
TU_FORMS = re.compile(r"(?<![\w'’])(?:hai|tu|ti|te|tuo|tua|tuoi|tue|sei|eri|avevi)(?![\w'’])", _I)

INFINITIVE_VI = re.compile(r"(?<![\w'’])(?P<stem>[a-zà-ù]{2,}?)(?P<end>ar|er|ir|or|ur)vi(?:lo|la|li|le|ne)?(?![\w'’])", _I)
# the verbs whose "vi" is a place ("there"): "andarvi", "esservi", "aggiungervi", "mettervi"
PLACE_VERBS = ("and", "ven", "torn", "entr", "rest", "riman", "st", "ess", "abit", "viv", "arriv", "giung", "aggiung",
               "mett", "inser", "trov", "sal", "scend", "pass", "sost", "ritorn", "port", "cad", "nasc", "mor")

PERSON_CLASH = re.compile(r"(?<![\w'’])(?:ha|hai|hanno|abbiamo|avete|è|sei|siamo|siete)\s+(?:\w+\s+)?[a-zà-ù]{2,}"
                          r"(?:at|ut|it|st|ert|ess|ott|ont)[oaie]\s+io(?![\w'’])|"
                          r"(?<![\w'’])(?<!\bmio\s)(?<!\bil\s)(?<!\bun\s)io\s+(?:hai|ha|hanno|sei)(?![\w'’])", _I)

GERUNDS = re.compile(r"(?<![\w'’])(?P<one>[a-zà-ù]{2,}(?:ando|endo))\s+(?P<two>[a-zà-ù]{2,}(?:ando|endo))(?![\w'’])", _I)
SET_PHRASE = re.compile(r"(?<![\w'’])prender(?:mi|ti|ci|vi)\s+(?:forma|vita|piede|corpo)(?![\w'’])", _I)

# nouns and adverbs in -ando / -endo ("quando", "il dividendo") that are no gerund
NOT_GERUNDS = {"quando", "comando", "comandi", "dividendo", "reverendo", "tremendo", "stupendo", "orrendo", "nefando",
               "mando", "prebenda", "faccenda", "agenda", "leggenda", "merenda", "vicenda", "tenda", "benda", "offerendo"}


def third_you(plain: str) -> bool:
    """"lo ringrazio" in a sentence that speaks to the listener as "tu" (see the docstring)."""
    return bool(THANKED.search(plain) and TU_FORMS.search(plain))


def plural_infinitive(plain: str) -> bool:
    """An infinitive with "vi" (to them) whose verb the dictionary has, never the "vi" of a place."""
    from engine.assistant.style.italian_words import _load

    dictionary = _load()[0]
    if dictionary is None:
        return False
    for match in INFINITIVE_VI.finditer(plain):
        stem, end = match.group("stem").lower(), match.group("end").lower()
        if stem.endswith(PLACE_VERBS):
            continue
        if any(candidate in dictionary.words for candidate in (stem + end + "e", stem + end + "re", stem + "rre")):
            return True
    return False


def person_clash(plain: str) -> bool:
    return bool(PERSON_CLASH.search(plain))


def double_gerund(plain: str) -> bool:
    """Two gerunds side by side, each a form of a verb (nouns in -ando / -endo, NOT_GERUNDS, are not)."""

    return any(match.group("one").lower() not in NOT_GERUNDS and match.group("two").lower() not in NOT_GERUNDS
               for match in GERUNDS.finditer(plain))


def set_phrase(plain: str) -> bool:
    return bool(SET_PHRASE.search(plain))


def kinds(plain: str, one_listener: bool = True) -> list[str]:
    """The kinds of this module one sentence holds (plural_you and broken_idiom are speech_slips' own kinds)."""
    found = ["person_clash"] * person_clash(plain)
    found += ["double_gerund"] * double_gerund(plain) + ["broken_idiom"] * set_phrase(plain)
    if one_listener:
        found += ["third_you"] * third_you(plain) + ["plural_you"] * plural_infinitive(plain)
    return found


NOTES = {
    "third_you": "You speak to them as \"tu\": thank or greet them with \"ti\" (\"ti ringrazio\", \"ti saluto\"), never "
                 "\"lo\" / \"la\", as of someone else.",
    "person_clash": "The verb and its subject do not agree (\"mi ha trovata io\"): say it plainly, \"sono io che ti ho "
                    "trovata\", \"mi hai trovata qui\", in correct Italian.",
    "double_gerund": "Two gerunds stand side by side (\"ridendo leggendo\"): keep one, or join them with \"e\" "
                     "(\"ridendo e leggendo\").",
}

__all__ = ["NOTES", "double_gerund", "kinds", "person_clash", "plural_infinitive", "set_phrase",
           "third_you"]
