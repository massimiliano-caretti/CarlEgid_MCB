"""
The shared reading of an edit request (Italian and English) for the deterministic plans (plans/__init__.py).

  clauses(message)      the message cut into the requests it holds ("sposta la slide 4 dopo la prima e cambia il
                        tema in scuro" -> two), quoted text kept whole
  plain(clause)         lower-cased, apostrophes and quotes unified, polite words and end punctuation dropped
  quoted(clause)        the texts between quotes («...», "...", “...”), in order
  position(word, total) 1-based position of "3", "terza", "third", "ultima" / "last" (total), "penultima"
  value_text(word)      a number as the user wrote it ("1,80" -> "1.8"), else the word itself
  stem_match(word, names)  the name of `names` the word means ("prezzi" -> "Prezzo", "quantità" -> "Quantità")
"""

from __future__ import annotations

import re

ORDINALS = {
    "prima": 1, "primo": 1, "first": 1, "1st": 1, "seconda": 2, "secondo": 2, "second": 2, "2nd": 2,
    "terza": 3, "terzo": 3, "third": 3, "3rd": 3, "quarta": 4, "quarto": 4, "fourth": 4, "4th": 4,
    "quinta": 5, "quinto": 5, "fifth": 5, "5th": 5, "sesta": 6, "sesto": 6, "sixth": 6, "6th": 6,
    "settima": 7, "settimo": 7, "seventh": 7, "ottava": 8, "ottavo": 8, "eighth": 8, "nona": 9, "nono": 9,
    "ninth": 9, "decima": 10, "decimo": 10, "tenth": 10,
}
NUMBER_WORDS = {"uno": 1, "una": 1, "one": 1, "due": 2, "two": 2, "tre": 3, "three": 3, "quattro": 4, "four": 4,
                "cinque": 5, "five": 5, "sei": 6, "six": 6, "sette": 7, "seven": 7, "otto": 8, "eight": 8,
                "nove": 9, "nine": 9, "dieci": 10, "ten": 10}
LAST = {"ultima", "ultimo", "last", "final", "finale"}
BEFORE_LAST = {"penultima", "penultimo", "second-last", "second last"}
# a number word: digits, an ordinal, a number word, last / before last
NUM = (r"(?:\d{1,4}|" + "|".join(sorted(set(ORDINALS) | set(NUMBER_WORDS) | LAST | BEFORE_LAST, key=len, reverse=True))
       + r")")

# The verbs that start a request: a clause boundary after " e " / " and " (lower-cased stems)
VERBS = (r"(?:aggiung\w*|aggiungi|sposta\w*|spost\w*|metti\w*|cambi\w*|modific\w*|elimin\w*|cancell\w*|togli\w*|"
         r"rimuov\w*|rinomin\w*|rendi\w*|trasform\w*|crea\w*|fai\b|fammi|inserisc\w*|imposta\w*|scambi\w*|duplic\w*|"
         r"color\w*|formatt\w*|ordin\w*|scrivi\w*|riscriv\w*|accorci\w*|usa\b|move|put|add|change|delete|remove|"
         r"rename|make|turn|create|insert|set|swap|duplicate|colou?r|format|sort|write|rewrite|shorten|use|show|"
         r"mostra\w*|draw|disegna\w*|then)")
_SPLIT = re.compile(r"\s*(?:[;\n]+|(?<!\d)[.!?]+(?=\s|$)|,?\s+(?:e\s+poi|and\s+then|poi|then)\s+|,\s+(?:e|and)\s+"
                    r"(?=" + VERBS + r")|\s+(?:e|ed|and)\s+(?=" + VERBS + r"\b)|,\s+(?=" + VERBS + r"\b))\s*", re.I)
_QUOTED = re.compile(r"«([^»]{1,300})»|“([^”]{1,300})”|\"([^\"]{1,300})\"|(?<![\w])'([^']{1,300})'(?![\w])")
_POLITE = re.compile(r"\b(?:per\s+favore|per\s+piacere|perfavore|grazie|please|thanks|thank\s+you|puoi|potresti|"
                     r"vorrei\s+che\s+tu|can\s+you|could\s+you|would\s+you|ti\s+prego)\b[,!]?", re.I)


def _protect(text: str) -> tuple[str, list[str]]:
    kept: list[str] = []

    def keep(match: re.Match) -> str:
        kept.append(match.group(0))
        return f"\x00{len(kept) - 1}\x00"

    return _QUOTED.sub(keep, text), kept


def _restore(text: str, kept: list[str]) -> str:
    return re.sub(r"\x00(\d+)\x00", lambda match: kept[int(match.group(1))], text)


def clauses(message: str) -> list[str]:
    """The requests of the message, in order (quoted text never cut)."""
    text, kept = _protect(" ".join(str(message or "").replace("’", "'").split()))
    parts = [_restore(part, kept).strip(" ,") for part in _SPLIT.split(text)]
    return [part for part in parts if part and re.search(r"\w", part)]


def plain(clause: str) -> str:
    """The clause as the patterns read it (quotes kept as «...»; "puoi spostare la slide" read as "sposta la slide")."""
    text = str(clause or "").replace("’", "'").replace("“", "«").replace("”", "»")
    text = re.sub(r"\"([^\"]*)\"", r"«\1»", text)
    text = _POLITE.sub(" ", text)
    text = " ".join(text.split()).strip(" .!?,;:").lower()
    first, _, rest = text.partition(" ")
    found = _INFINITIVE.fullmatch(first)
    if found and found.group(1) in IMPERATIVE:
        text = (IMPERATIVE[found.group(1)] + (found.group(2) or "") + (" " + rest if rest else "")).strip()
    return text


# Italian infinitives after "puoi / potresti / vorrei" read as the imperative the patterns know (clitic kept)
IMPERATIVE = {"spostar": "sposta", "metter": "metti", "portar": "porta", "eliminar": "elimina", "cancellar": "cancella",
              "toglier": "togli", "rimuover": "rimuovi", "rinominar": "rinomina", "cambiar": "cambia",
              "modificar": "modifica", "aggiunger": "aggiungi", "inserir": "inserisci", "crear": "crea", "far": "fai",
              "render": "rendi", "trasformar": "trasforma", "scambiar": "scambia", "duplicar": "duplica",
              "colorar": "colora", "impostar": "imposta", "formattar": "formatta", "mostrar": "mostra",
              "disegnar": "disegna", "aggiornar": "aggiorna", "corregger": "correggi"}
_INFINITIVE = re.compile(r"(\w+?)e?(la|lo|le|li)?")


def quoted(clause: str) -> list[str]:
    """The quoted texts of the clause, original case."""
    found = []
    for match in _QUOTED.finditer(str(clause or "").replace("’", "'")):
        found.append(next(group for group in match.groups() if group is not None).strip())
    return [text for text in found if text]


def original_case(clause: str, lowered: str) -> str:
    """`lowered` (a piece of plain(clause)) with the case it has in the clause, when found there."""
    at = str(clause or "").lower().find(lowered)
    return clause[at:at + len(lowered)] if at >= 0 else lowered


def position(word: str, total: int) -> int | None:
    """A 1-based position, None when the word names none."""
    text = str(word or "").strip().lower()
    if text.isdigit():
        return int(text)
    if text in ORDINALS:
        return ORDINALS[text]
    if text in NUMBER_WORDS:
        return NUMBER_WORDS[text]
    if text in LAST:
        return total if total else None
    if text in BEFORE_LAST:
        return total - 1 if total > 1 else None
    return None


def value_text(word: str) -> str:
    """A number as CarlEgid writes it ("1,80" -> "1.8", "1.500" -> "1500", "4" -> "4"); text unchanged."""
    text = str(word or "").strip().strip("€$ ").strip()
    if re.fullmatch(r"-?\d{1,3}(?:\.\d{3})+", text):          # 1.500 (Italian thousands)
        text = text.replace(".", "")
    elif re.fullmatch(r"-?\d+,\d+", text):
        text = text.replace(",", ".")
    if re.fullmatch(r"-?\d+(?:\.\d+)?", text):
        number = float(text)
        return str(int(number)) if number.is_integer() else repr(number)
    return str(word or "").strip()


def _stem(word: str) -> str:
    text = re.sub(r"[^\w]", "", str(word or "").lower())
    for accent, plain_letter in (("à", "a"), ("è", "e"), ("é", "e"), ("ì", "i"), ("ò", "o"), ("ù", "u")):
        text = text.replace(accent, plain_letter)
    return text[:-1] if len(text) > 4 and text[-1] in "aeiosy" else text


def stem_match(words: str, names: list[str]) -> str | None:
    """The one name of `names` the words mean (exact, then by stem: "prezzi" -> "Prezzo"); None when none or several."""
    wanted = " ".join(str(words or "").lower().split()).strip("«» ")
    if not wanted:
        return None
    exact = [name for name in names if name.strip().lower() == wanted]
    if len(exact) == 1:
        return exact[0]
    stems = {name: " ".join(_stem(part) for part in name.split()) for name in names if name.strip()}
    target = " ".join(_stem(part) for part in wanted.split())
    found = [name for name, stem in stems.items() if stem and (stem == target or (len(stem) >= 4 and (
        target.startswith(stem) or stem.startswith(target)) and min(len(stem), len(target)) >= 4))]
    return found[0] if len(found) == 1 else None


# The articles and prepositions before a name ("dei prezzi", "della colonna", "of the", "the")
ARTICLE = (r"(?:(?:il|lo|la|i|gli|le|un|uno|una|del|dello|della|dei|degli|delle|di|da|dal|dalla|dai|al|alla|ai|"
           r"agli|alle|sul|sulla|sui|nel|nella|nei|the|a|an|of|for)\s+|(?:l|un|dell|all|nell|sull|dall)'\s*)*")


def strip_articles(text: str) -> str:
    return re.sub(r"^" + ARTICLE, "", str(text or "").strip(), flags=re.I).strip()


__all__ = ["ARTICLE", "NUM", "clauses", "original_case", "plain", "position", "quoted", "stem_match",
           "strip_articles", "value_text"]
