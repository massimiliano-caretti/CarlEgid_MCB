"""
The masculine article that does not fit the word after it (Italian; the owner's chat of 17 November 2026, 17:39, the main
person, qwen3.5:9b: "gli risultati del Totocalcio"). The form of the masculine article is set by the sound the next word
begins with (Serianni, Grammatica italiana IV.9-IV.17), so a wrong one has a single right form and needs no model:

  before s + consonant, z, gn, ps, pn   lo / gli, uno, dello / degli, nello / negli ...   ("gli studenti", "uno zaino")
  before a vowel                        l' / gli, dell' / degli, nell' / negli ...         ("l'amico", "gli amici")
  before any other consonant            il / i, del / dei, nel / nei ...                   ("il libro", "i risultati")

fix(text) puts the right form in place: "gli risultati" -> "i risultati", "dei strati" -> "degli strati", "nel stesso"
-> "nello stesso", "Il evento" -> "L'evento", "dello difensore" -> "del difensore", "un scambio" -> "uno scambio".
Only before a word the ITALIAN dictionary knows (italian_words.py; no dictionary = nothing; an English term such as
"output" or "agent" keeps the article it was given), in lower case (a name keeps its own article), with no foreign
letter (k, w, x, y, j, h) and not beginning with i / u before a vowel ("ieri", "uomo": their article varies), never a
word of the person's own message nor a word of grammar ("dai un consiglio"). Never mended: "lo" and "uno" alone (a
pronoun, "lo so"; a number), "ai" / "dai" / "dagli" (also "hai", "dai!", "dagli tempo"), and "gli" unless a plural
noun in -i follows that is no verb form ("gli dici", "gli porti", "gli fu detto": the pronoun); "gli dei" is right.
A feminine article is only elided before a vowel ("la idea" -> "l'idea", "una amica" -> "un'amica": ELIDED). Quotes and code are left as written.
Measured on her 1305 saved answers and their 2062 talk lines (2026-11-18): 18 mended, all wrong before.
"""

from __future__ import annotations

import re

IMPURE = re.compile(r"^(?:s[bcdfgklmnpqrstvz]|z|gn|ps|pn)")      # "lo" / "gli" sounds
VOWEL = re.compile(r"^[aeiouàèéìòù]")
SKIP = re.compile(r"^(?:[iu][aeiouàèéìòù])|[kwxyjh]")            # "ieri", "uomo"; foreign letters
# article -> its form before IMPURE, before a vowel, before another consonant
FORMS = {
    "il": ("lo", "l'", "il"), "i": ("gli", "gli", "i"), "gli": ("gli", "gli", "i"),
    "del": ("dello", "dell'", "del"), "dello": ("dello", "dell'", "del"), "dei": ("degli", "degli", "dei"),
    "degli": ("degli", "degli", "dei"), "nel": ("nello", "nell'", "nel"), "nello": ("nello", "nell'", "nel"),
    "nei": ("negli", "negli", "nei"), "negli": ("negli", "negli", "nei"), "al": ("allo", "all'", "al"),
    "allo": ("allo", "all'", "al"), "agli": ("agli", "agli", "ai"), "dal": ("dallo", "dall'", "dal"),
    "dallo": ("dallo", "dall'", "dal"), "sul": ("sullo", "sull'", "sul"), "sullo": ("sullo", "sull'", "sul"),
    "sui": ("sugli", "sugli", "sui"), "sugli": ("sugli", "sugli", "sui"), "quei": ("quegli", "quegli", "quei"),
    "quegli": ("quegli", "quegli", "quei"), "bei": ("begli", "begli", "bei"), "begli": ("begli", "begli", "bei"),
    "un": ("uno", "un", "un"),
}
RIGHT_AS_IS = {("gli", "dei"), ("gli", "dèi"), ("degli", "dei"), ("agli", "dei")}   # "gli dei": the irregular plural
# a word of grammar after the article is no noun of it
FUNCTION = {"un", "una", "uno", "il", "lo", "la", "le", "gli", "e", "ed", "o", "od", "a", "ad", "in", "di", "da", "su",
            "ogni", "altro", "altra", "altri", "altre", "anche", "ancora", "oggi", "ora", "ecco", "io", "ieri", "adesso",
            "ai", "al", "allo", "alla", "agli", "alle", "è", "era", "ero", "ho", "ha", "hai", "abbiamo", "avete",
            "hanno", "se", "si", "sì", "mi", "ti", "ci", "vi", "ne", "non", "più", "meno", "molto", "poco", "tutto",
            "tutti", "tutte", "quando", "come", "dove", "anzi", "ovvero", "oppure", "invece", "inoltre", "insieme"}
ARTICLE = re.compile(r"(?<![\w'’])(" + "|".join(sorted(FORMS, key=len, reverse=True)) + r")\s+([a-zà-ù]{2,})(?![\w'’-])",
                     re.IGNORECASE)
SHOWN = re.compile(r"```.*?(?:```|$)|`[^`\n]*`|https?://\S+|\"[^\"\n]*\"|“[^”\n]*”|«[^»\n]*»", re.DOTALL)
PARTICIPLE = re.compile(r"(?:at|it|ut)i$")       # "risultati": a participle or a noun, never a verb "gli" governs
# second-person and other finite forms in -i that "gli" governs as a pronoun ("gli dici", "gli hai")
FINITE_I = {"dici", "fai", "dai", "vai", "hai", "stai", "sai", "puoi", "vuoi", "devi", "sei", "tieni", "vieni", "metti",
            "scrivi", "chiedi", "rispondi", "offri", "apri", "credi", "piaci", "fosti", "foste", "eri", "avevi"}


def _italian(word: str) -> bool:
    """The word is in the Italian dictionary (never the English word list italian_words.known also accepts)."""
    from engine.assistant.style import italian_words

    dictionary, extra, _ = italian_words._load()
    return dictionary is not None and (word in extra or dictionary.known(word))


def _sound(word: str) -> int:
    """0 = s + consonant / z / gn / ps / pn, 1 = a vowel, 2 = another consonant."""
    return 0 if IMPURE.match(word) else 1 if VOWEL.match(word) else 2


def _pronoun_verb(word: str) -> bool:
    """After "gli", a word that may be the verb of the pronoun: anything but a plural in -i, a finite form in -i
    (FINITE_I), or a present / subjunctive in -i of a verb in -are / -ere / -ire ("porti" of "portare")."""
    if not word.endswith("i") or word in FINITE_I:
        return True
    if PARTICIPLE.search(word):
        return False
    stem = word[:-1]
    return any(_italian(stem + ending) for ending in ("are", "ere", "ire", "iare"))


def wrong(text: str, request: str = "") -> list[tuple[int, int, str]]:
    """(start, end, right words) of every article that does not fit its word ([] without a dictionary)."""
    from engine.assistant.style.italian_words import available

    if not text or not ARTICLE.search(text) or not available():
        return []
    shown = [(match.start(), match.end()) for match in SHOWN.finditer(text)]
    his = set(re.findall(r"[a-zà-ù]+", str(request or "").lower()))
    out = []
    for match in ARTICLE.finditer(text):
        article, word = match.group(1), match.group(2)
        lowered = article.lower()
        if word in FUNCTION or word != word.lower() or SKIP.search(word) or word in his \
                or (lowered, word) in RIGHT_AS_IS or any(start <= match.start() < end for start, end in shown):
            continue
        right = FORMS[lowered][_sound(word)]
        if right == lowered or not _italian(word) or (lowered == "gli" and _pronoun_verb(word)):
            continue
        if article[0].isupper():
            right = right[0].upper() + right[1:]
        out.append((match.start(), match.end(), right + word if right.endswith("'") else f"{right} {word}"))
    return out


# The feminine article before a vowel is elided (their talk of 23 November, 21:51: "La idea era..."): "l'idea",
# "dell'acqua", "un'amica"; "i" / "u" before a vowel keep it ("la iena", "la uova" never: SKIP), a name too
NOUN_FLAGS = set("OQSR")                  # it_IT: a noun headword's first flag (talk_grammar's)
ELIDED = {"la": "l'", "della": "dell'", "nella": "nell'", "alla": "all'", "dalla": "dall'", "sulla": "sull'",
          "una": "un'"}
FEMININE = re.compile(r"(?<![\w'’])(" + "|".join(ELIDED) + r")\s+([aeiouàèéìòù][a-zà-ù]+)(?![\w'’-])", re.IGNORECASE)


def _headword(word: str) -> bool:
    """A noun the dictionary lists as itself ("idea", "isola", "immagine"), never a verb's form ("immagino", "avrai")."""
    from engine.assistant.style import italian_words
    from engine.assistant.style.word_sense import stems

    dictionary = italian_words._load()[0]
    if dictionary is None or word not in dictionary.words:
        return False
    flags = dictionary.words[word]                       # "X": a verb form taking clitics ("avrai", "accolgo")
    return flags[:1] in NOUN_FLAGS or ("X" not in flags and not any(base.endswith(("are", "ere", "ire"))
                                                                     for base in stems(word)))


def elisions(text: str, request: str = "") -> list[tuple[int, int, str]]:
    """(start, end, right words) of every feminine article left whole before a vowel."""
    shown = [(match.start(), match.end()) for match in SHOWN.finditer(text)]
    his = set(re.findall(r"[a-zà-ù]+", str(request or "").lower()))
    out = []
    for match in FEMININE.finditer(text):
        article, word = match.group(1), match.group(2)
        if word in FUNCTION or SKIP.search(word) or word in his or not _italian(word) \
                or any(start <= match.start() < end for start, end in shown):
            continue
        if article.lower() == "la" and not _headword(word):
            continue                                     # "la immagino": the pronoun, whose elision is free
        right = ELIDED[article.lower()]
        out.append((match.start(), match.end(), (right[0].upper() + right[1:] if article[0].isupper() else right) + word))
    return out


def fix(text: str, request: str = "") -> str:
    """The text with each wrong article in its right form (unchanged when none or without a dictionary)."""
    from engine.assistant.style.italian_words import available

    found = wrong(text, request) + (elisions(text, request) if text and available() and FEMININE.search(text) else [])
    for start, end, right in sorted(found, reverse=True):
        text = text[:start] + right + text[end:]
    return text


__all__ = ["ELIDED", "FORMS", "elisions", "fix", "wrong"]
