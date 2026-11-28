"""
Agreement a dictionary cannot see, every word being a word (the owner's chat of 24 November 2026, qwen3.5:9b):
"qualcuno che sia onesto e curiosa" (two adjectives of one person joined by "e", of two genders) and "Sogno molto
strani" (a singular noun, then a plural adjective). Italian only, quotes left out, pure text; a hit writes the
sentence again with its note (as a slip does). Both need the machine's dictionary (italian_words): without one,
nothing is judged.

  mixed_gender     two gendered adjectives joined by "e" / "o" / "ma", one in -o and the other in -a ("onesto e
                   curiosa"; "stanca ma felice" passes: "felice" has no gender) right after a copula or a verb of feeling
                   ("che sia", "sono", "mi sento"), an indefinite article between them too ("sono un'onesto e curiosa
                   amica", their talk of 24 November, 16:46): one subject; an adjective is a stem the dictionary knows
                   in all four forms (-o, -a, -i, -e), and the same stem twice passes. A man's "onesta e curioso" counts
                   the same. A verb is no adjective: a word in -o before an article or "che" ("ti sia piaciuta e
                   capisco il tuo bisogno", the false hit of that talk's draft) and a pair after a clitic ("ti sia
                   piaciuta": a compound tense of another subject) pass. And the elided feminine article before a
                   masculine form ("un'altro", "un'onesto": 2 in their 2703 talk lines, both true)
  adjective_number a singular noun in -o / -a at the sentence start or after a singular article, an intensifier
                   ("molto", "così", "davvero"...), then a plural adjective in -i / -e with nothing after it but the sentence's end
                   or a conjunction ("Sogno molto strani quando..."); "li trovo molto utili" (a verb before) passes

  adjective_gender a noun in -o after a masculine article or possessive, then an adjective in -a (the other way round
                   too: "sullo schermo luminosa", their talk of 26 November, 15:45); a word that can be a verb ("il
                   tempo passa") passes (MEASURED)

found(text, language) -> [(kind, start, end)]; NOTES the corrections.
"""

from __future__ import annotations

import re
from engine.assistant.language.self_claim_words import SENTENCE
from engine.assistant.style.self_gender import adjective_stem   # one rule for the talks and the chats (24 Nov)

QUOTED = re.compile(r"\"[^\"]*\"|“[^”]*”|«[^»]*»")
# the pair said of one subject: right after a copula or a verb of feeling ("che sia onesto e curiosa")
PAIR = re.compile(r"(?<!\w)(?P<clitic>(?:mi|ti|ci|vi|gli|le|si)\s+)?(?:sia|sono|sei|è|essere|resto|rimango|mi\s+sento|"
                  r"ti\s+senti|mi\s+sentivo|ero|eri|sarò|sarei|sembri|sembro|diventare|divento)\s+"
                  r"(?:(?:molto|così|tanto|davvero|un\s+po['’]|sempre|anche|più)\s+)?(?:(?:un|una|uno)\s+|un['’]\s*)?"
                  r"(?P<one>[a-zà-ù]{3,})(?P<end1>[oa])\s+(?:e|ma|ed)\s+(?:(?:molto|così|tanto|davvero|anche|più)\s+)?"
                  r"(?P<two>[a-zà-ù]{3,})(?P<end2>[oa])(?!\w)(?P<after>\s+(?:il|lo|la|i|gli|le|un|una|uno|l['’]|che)(?!\w))?")
ELIDED = re.compile(r"(?<!\w)un['’]\s*(?P<stem>[a-zà-ù]{3,})o(?!\w)")      # "un'altro": an elided feminine article
INTENSIFIER = r"(?:molto|così|davvero|proprio|piuttosto|tanto|assai|troppo|un\s+po['’])"
NUMBER = re.compile(rf"(?:^[\W_]*|(?<=[.!?…]\s)|(?<!\w)(?:un|il|lo|uno|una|la|quel|quella|questo|questa)\s+)"
                    rf"(?P<noun>[a-zà-ù]{{3,}})\s+{INTENSIFIER}\s+(?P<adj>[a-zà-ù]{{3,}})"
                    r"(?=\s*(?:[.,;:!?…]|$)|\s+(?:quando|che|se|perché|ma|e|ed|come|mentre)\b)", re.IGNORECASE)
# a singular noun in -o / -a before a plural adjective in -i / -e (a noun in -e or -i may be of either number)
OTHER_NUMBER = {("o", "i"), ("a", "e")}


def mixed_gender(plain: str) -> bool:
    lowered = plain.lower()
    for match in PAIR.finditer(lowered):
        if match.group("end1") == match.group("end2") or match.group("one") == match.group("two") or \
                match.group("clitic") or match.group("after"):
            continue                                   # one gender, a compound tense, or a verb with its object
        if adjective_stem(match.group("one")) and adjective_stem(match.group("two")):
            return True
    return any(adjective_stem(match.group("stem")) for match in ELIDED.finditer(lowered))


def adjective_number(plain: str) -> bool:
    for match in NUMBER.finditer(plain):
        noun, adjective = match.group("noun").lower(), match.group("adj").lower()
        if (noun[-1], adjective[-1]) in OTHER_NUMBER and adjective_stem(adjective[:-1]):
            return True
    return False


# "sullo schermo luminosa" (their talk of 26 November, 15:45): a noun in -o after a masculine article, then an adjective
# in -a (or the other way round); a word that can be a verb ("il tempo passa") is no adjective here
NOUN_ADJECTIVE = re.compile(
    r"(?<![\w'’])(?:(?P<masc>il|lo|un|uno|del|dello|al|allo|dal|dallo|nel|nello|sul|sullo|col|quel|questo|mio|tuo|suo|"
    r"nostro)|(?P<fem>la|una|della|alla|dalla|nella|sulla|quella|questa|mia|tua|sua|nostra))\s+"
    r"(?P<noun>[a-zà-ù]{3,}[oa])\s+(?P<adj>[a-zà-ù]{2,}(?:os|iv|esc|ic|ian))(?P<end>[oa])(?!\w)", re.IGNORECASE)
# only an adjective's own ending is judged (-oso, -ivo, -esco, -ico, -iano): "prima", "sola", "forte", "cosa" after a
# noun are no adjectives of it (49 hits on their 2809 talk lines with any ending, 2 with these, both true: "lo
# schermo luminosa", "il filosofo tedesca"); a verb form ("il mio cervello riesca") passes


def adjective_gender(plain: str) -> bool:
    from engine.assistant.style.italian_words import known

    for match in NOUN_ADJECTIVE.finditer(plain.lower()):
        noun, stem, end = match.group("noun"), match.group("adj"), match.group("end")
        wanted = "o" if match.group("masc") else "a"
        if noun[-1] != wanted or end == wanted or not adjective_stem(stem):
            continue                                   # a noun of the other ending, or the adjective agrees
        if not any(known(stem + ending) for ending in ("are", "ere", "ire", "ono", "ano")):
            return True                                # never a verb ("il tempo passa", "la pagina leggo")
    return False


def found(text: str, language: str = "it") -> list[tuple[str, int, int]]:
    """(kind, start, end) of each sentence of an Italian line holding one of these slips (see the docstring)."""
    from engine.assistant.style.italian_words import available

    if not str(language or "it").lower().startswith("it") or not text or not available():
        return []
    out = []
    for sentence in SENTENCE.finditer(text):
        plain = QUOTED.sub(" ", sentence.group(0))
        out += [(kind, sentence.start(), sentence.end()) for kind, check in (
            ("mixed_gender", mixed_gender), ("adjective_number", adjective_number),
            ("adjective_gender", adjective_gender)) if check(plain)]
    return out


# the notes give the right forms only: the wrong example a note quoted came back in its rewrite (24 November, 16:46)
NOTES = {
    "mixed_gender": "An article and the adjectives of one person have one gender: give them all the gender of whom "
                    "they speak of (\"un'amica onesta e curiosa\", \"un amico onesto e curioso\"), in correct Italian.",
    "adjective_gender": "A noun and its adjective have one gender: make them agree (\"lo schermo luminoso\", \"la "
                        "pagina luminosa\"), in correct Italian.",
    "adjective_number": "A noun and its adjective have one number: make them agree (\"un sogno molto strano\", "
                        "\"sogni molto strani\"), in correct Italian.",
}
KINDS = tuple(NOTES)

MEASURED = "adjective_gender 2 lines, both true"

__all__ = ["KINDS", "MEASURED", "NOTES", "adjective_gender", "adjective_number", "found", "mixed_gender"]
