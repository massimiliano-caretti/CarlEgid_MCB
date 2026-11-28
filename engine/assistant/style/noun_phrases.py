"""
The noun phrases the gender review turns ("caro amico", "buoni amici", "entrambi"), only where they name the one
spoken to or the two of them, and with their article agreeing.

Found 2026-11-22 (the language review): the tables of gender_agreement.WE_PRONOUNS were replaced anywhere in a line,
as pronouns are: "Ho un caro amico a Roma" (a third person) became "Ho un cara amica a Roma", "Sei un caro amico"
said to a woman "Sei un cara amica" (the article left masculine), "entrambi i libri" "entrambe i libri", "ho
incontrato due amici" "due amiche". A noun phrase is not a pronoun: what it names decides, and its article follows it.

  called(text, table, gender)  a phrase calling the one spoken to ("caro amico", "amico mio", "mio caro"): changed when
                               it is a vocative (at the start of its sentence, after a mark, "ciao", "grazie", "o"),
                               or the predicate of "tu" ("sei un caro amico" -> "sei una cara amica", the article
                               agreeing); anywhere else ("ho un caro amico", "è un amico mio") it is someone else.
  ours(text, table, gender)    a phrase of the two of them ("tra amici", "buoni amici", "entrambi"): changed only in a
                               sentence of "noi" (noi, ci, siamo, a verb in -iamo, nostro...), its article agreeing
                               ("dei buoni amici" -> "delle buone amiche"); "entrambi" / "tutti e due" before an
                               article are a noun's ("entrambi i libri") and stay; "tra amici", "siamo amici" name
                               them anywhere in their line (OUR_AMONG).

`table` maps the forms to change to the right ones (masculine -> feminine for a woman, the inverse for a man);
`gender` is the gender they are made ("feminine" / "masculine"). Quotes and code never change.
"""

from __future__ import annotations

import re

PROTECTED = re.compile(r"```.*?```|`[^`\n]*`|\"[^\"\n]*\"|“[^”\n]*”|«[^»\n]*»", re.DOTALL)
TO_FEMININE = {"un": "una", "il": "la", "lo": "la", "del": "della", "al": "alla", "nel": "nella", "dal": "dalla",
               "col": "con la", "sul": "sulla", "quel": "quella", "questo": "questa", "mio": "mia", "tuo": "tua",
               "i": "le", "gli": "le", "dei": "delle", "degli": "delle", "ai": "alle", "agli": "alle", "nei": "nelle",
               "negli": "nelle", "dai": "dalle", "dagli": "dalle", "sui": "sulle", "sugli": "sulle", "quei": "quelle",
               "quegli": "quelle", "questi": "queste", "miei": "mie", "tuoi": "tue", "nostri": "nostre", "tanti": "tante",
               "molti": "molte", "pochi": "poche"}
TO_MASCULINE = {feminine: masculine for masculine, feminine in TO_FEMININE.items()
                if masculine not in ("lo", "gli", "degli", "agli", "negli", "dagli", "sugli", "quegli")}
TO_MASCULINE["un'"] = "un"
DETERMINER = re.compile(r"(?P<det>\b(?:" + "|".join(sorted({*TO_FEMININE, *TO_FEMININE.values()}, key=len, reverse=True))
                        + r")\s+|\bun['’])$", re.IGNORECASE)
VOCATIVE_BEFORE = re.compile(r"(?:^|[,.!?;:(\n—–-]|\b(?:ciao|grazie|o|oh|ehi|salve|buongiorno|buonasera|buonanotte))\s*$",
                             re.IGNORECASE)
YOU_ARE = re.compile(r"\b(?:sei|eri|sarai|saresti|resti|rimani|tu\s+sei|sei\s+stat[oa]|sei\s+diventat[oa])\s+"
                     r"(?:(?:proprio|davvero|sempre|anche|ancora|così)\s+)*$",
                     re.IGNORECASE)
WE_MARK = re.compile(r"\b(?:noi|ci|siamo|eravamo|saremo|nostr[oaie]|\w+iamo|\w+avamo|\w+evamo|\w+ivamo)\b", re.IGNORECASE)
ARTICLE_AFTER = re.compile(r"\s+(?:i|gli|le|l['’]|questi|queste|quei|quelle|miei|mie|tuoi|tue|nostri|nostre)\b",
                           re.IGNORECASE)
SENTENCE_START = re.compile(r"[.!?\n]")
# a possessive after the noun agrees too ("Sei un caro amico mio" -> "Sei una cara amica mia")
POSSESSIVES = {"mio": "mia", "tuo": "tua", "suo": "sua", "nostro": "nostra", "vostro": "vostra", "miei": "mie",
               "tuoi": "tue", "suoi": "sue", "nostri": "nostre", "vostri": "vostre"}
POSSESSIVE_AFTER = re.compile(r"\s+(" + "|".join({*POSSESSIVES, *POSSESSIVES.values()}) + r")(?![\w'’])", re.IGNORECASE)


def _cased(original: str, word: str) -> str:
    return word[:1].upper() + word[1:] if original[:1].isupper() else word


def _alternatives(items) -> str:
    return "|".join(re.escape(item).replace(r"\ ", r"\s+") for item in sorted(items, key=len, reverse=True))


def _article(det: str, gender: str, noun: str) -> str:
    """The determiner `det` (with its space) in `gender` before `noun` ("un" -> "una", "un'" before a vowel)."""
    word = det.strip().lower()
    table = TO_FEMININE if gender == "feminine" else TO_MASCULINE
    right = table.get(word, word)
    if right == "una" and noun[:1].lower() in "aeiouàèéìòù":
        return _cased(det, "un'")
    return _cased(det, right) + ("" if right.endswith("'") else " ")


def _rewrite(text: str, table: dict, gender: str, applies) -> str:
    if not text or not table:
        return text
    phrase = re.compile(rf"(?<![\w'’])({_alternatives(table)})(?![\w'’])", re.IGNORECASE)
    spans = [(found.start(), found.end()) for found in PROTECTED.finditer(text)]
    out, last = [], 0
    for match in phrase.finditer(text):
        if any(a <= match.start() < b for a, b in spans):
            continue
        before = text[last:match.start()]
        det = DETERMINER.search(before)
        head = text[:match.start() - (len(det.group(0)) if det else 0)]
        if not applies(text, match, head, bool(det)):
            continue
        right = _cased(match.group(1), table[" ".join(match.group(1).lower().split())])
        if det:
            out += [before[:det.start()], _article(det.group(0), gender, right)]
        else:
            out.append(before)
        out.append(right)
        last = match.end()
        owner = POSSESSIVE_AFTER.match(text, last)
        if owner and not right.lower().endswith(owner.group(1).lower()):
            word = owner.group(1).lower()
            mine = POSSESSIVES.get(word, word) if gender == "feminine" else \
                {feminine: masculine for masculine, feminine in POSSESSIVES.items()}.get(word, word)
            out.append(owner.group(0)[:owner.start(1) - owner.start()] + _cased(owner.group(1), mine))
            last = owner.end()
    return "".join(out) + text[last:]


def called(text: str, table: dict, gender: str) -> str:
    """The phrases calling the one spoken to, where they do (see the module docstring)."""
    def applies(whole: str, match: re.Match, head: str, determined: bool) -> bool:
        return (not determined and VOCATIVE_BEFORE.search(head) is not None) or (determined and
                                                                                YOU_ARE.search(head) is not None)
    return _rewrite(text, table, gender, applies)


def ours(text: str, table: dict, gender: str, among: dict | None = None) -> str:
    """The phrases of the two of them, in a sentence of "noi" (see the module docstring); `among` the ones that name
    them wherever they are said ("tra amici", "siamo amici": who else would be among friends in their talk)."""
    if among:
        text = _rewrite(text, among, gender, lambda whole, match, head, determined: True)

    def applies(whole: str, match: re.Match, head: str, determined: bool) -> bool:
        if ARTICLE_AFTER.match(whole, match.end()):
            return False                                  # "entrambi i libri": the noun's, not theirs
        starts = [found.end() for found in SENTENCE_START.finditer(whole, 0, match.start())]
        start = starts[-1] if starts else 0
        end = SENTENCE_START.search(whole, match.end())
        sentence = whole[start:end.start() if end else len(whole)]
        return WE_MARK.search(sentence.replace(match.group(0), " ")) is not None
    return _rewrite(text, table, gender, applies)


__all__ = ["called", "ours"]
