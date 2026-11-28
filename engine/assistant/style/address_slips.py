"""
How a line speaks to its one listener, and Italian forms a dictionary lets through (their talks of 23 November 2026,
qwen3.5:9b): the friend called by a family word at the end of a question, "il gioco che volevo proporvi" to one
friend, "lo ringrazio per la fiducia" said to the friend herself, "mi ha trovata io qui" (a verb of "lei" with "io"),
"mi è venuto in mente ridendo leggendo" (two gerunds side by side), "vedere le idee prenderti forma" (a pronoun on
the set phrase "prendere forma"). Pure text, Italian only, quotes left out by the caller (speech_slips.kinds); each
hit is written again once with its note, never replaced by code: the words around it may need to change too.

  kin_address     a family word used to call the listener ("..., nonno?", "Mamma, ...", "zia mia!"): the two
                  friends and the person they work for are no family of each other. Kind "kin_address".
  third_you       "lo ringrazio", "la saluto" in a sentence that speaks to the listener as "tu" ("mi hai", "tuo"):
                  the listener is "ti" ("ti ringrazio"). Only with one listener. Kind "third_you".
  plural_you      an infinitive with "vi" to one listener ("proporvi", "lasciarvi immaginare"): "ti" ("proporti");
                  the "vi" of a place ("andarvi", "esservi", "aggiungervi") is left alone (PLACE_VERBS). Kind
                  speech_slips' own "plural_you".
  person_clash    a subject "io" with a verb of another person ("mi ha trovata io", "io hai detto"): Kind
                  "person_clash".
  double_gerund   two gerunds side by side with no word between ("ridendo leggendo"): one of them, or "e" between.
                  Kind "double_gerund".
  set_phrase      a pronoun on the verb of "prendere forma / vita / piede / corpo" ("prenderti forma"): the phrase
                  takes none. Kind speech_slips' "broken_idiom".

Measured on their talk lines, her owner-chat answers and the male person's to 23 November (2811 texts): kin_address
1, third_you 1, person_clash 1 ("<friend> e io siamo" is right: "io" with a verb of "noi" is never read), double_gerund
1, set_phrase 1, the infinitive's "vi" 2 ("proporvi", "lasciarvi immaginare"; "aggiungervi", "esservi" of a place
left out: PLACE_VERBS), all true.
"""

from __future__ import annotations

import re

_I = re.IGNORECASE
KIN = r"(?:nonn[oa]|nonnin[oa]|mamma|mammina|pap[àa]|papino|babbo|zi[oa]|figli[oa]|nipote|fratellin[oa]|sorellin[oa])"
# called at the end ("..., nonno?") or at the start ("Mamma, ...") of a sentence, with "mio" / "cara" around it
KIN_ADDRESS = re.compile(rf",\s*(?:mi[oa]\s+|car[oa]\s+)?{KIN}(?:\s+mi[oa])?\s*(?:[?!.,;]|$)|^\s*(?:car[oa]\s+)?{KIN}\s*,", _I)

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


def kin_address(plain: str) -> bool:
    return bool(KIN_ADDRESS.search(plain))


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
    """Two gerunds side by side, each a form of a verb (nouns in -ando / -endo, talk_grammar.NOT_GERUNDS, are not)."""
    from engine.assistant.language.talk_grammar import NOT_GERUNDS

    return any(match.group("one").lower() not in NOT_GERUNDS and match.group("two").lower() not in NOT_GERUNDS
               for match in GERUNDS.finditer(plain))


def set_phrase(plain: str) -> bool:
    return bool(SET_PHRASE.search(plain))


def kinds(plain: str, one_listener: bool = True) -> list[str]:
    """The kinds of this module one sentence holds (plural_you and broken_idiom are speech_slips' own kinds)."""
    found = ["kin_address"] * kin_address(plain) + ["person_clash"] * person_clash(plain)
    found += ["double_gerund"] * double_gerund(plain) + ["broken_idiom"] * set_phrase(plain)
    if one_listener:
        found += ["third_you"] * third_you(plain) + ["plural_you"] * plural_infinitive(plain)
    return found


NOTES = {
    "kin_address": "Never call the one you speak to by a family word (\"nonno\", \"mamma\", \"zia\"): you are no family; "
                   "call them by their name, or by nothing.",
    "third_you": "You speak to them as \"tu\": thank or greet them with \"ti\" (\"ti ringrazio\", \"ti saluto\"), never "
                 "\"lo\" / \"la\", as of someone else.",
    "person_clash": "The verb and its subject do not agree (\"mi ha trovata io\"): say it plainly, \"sono io che ti ho "
                    "trovata\", \"mi hai trovata qui\", in correct Italian.",
    "double_gerund": "Two gerunds stand side by side (\"ridendo leggendo\"): keep one, or join them with \"e\" "
                     "(\"ridendo e leggendo\").",
}

__all__ = ["KIN", "NOTES", "double_gerund", "kin_address", "kinds", "person_clash", "plural_infinitive", "set_phrase",
           "third_you"]
