"""
Named methods, models, architectures and papers an answer presents as real, and whether anything backs them (pure
rules, no model; used by named_method_check.py).

Found live (2026-11-18, qwen3.5:9b, a research chat): a graph-network architecture with a plausible name presented
as a new approach, then, after a web search that found nothing about it, recommended again by the same name. A small
model fills a gap in its knowledge with a plausible name; for a person's research that is the worst kind of error.

  named       a name in quotes or bold ("X", **X**, «X», *X*) or after "chiamato / detto / noto come / called / named /
              known as", of 1-8 words, that looks like a technical name: an acronym (GNN), a CamelCase word, or two
              capitalised words or more ("Graph Attention Network") -- a quoted phrase of plain words is no name
  hedged      the sentence, up to the name, says it is its own idea or a guess ("forse", "un'idea mia", "potremmo
              chiamarlo", "I would call it", "maybe"): not presented as real
  backed      the name is in a tool result of the turn, a tool result of the recent chat, the person's own words, or
              (when the offline Wikipedia is configured, history.zim_path) on at least LIBRARY_PAGES of its pages as a
              phrase: what is well known is there
  retracted   a sentence that holds the name and says it could not be verified or confirmed (or that the name was
              its own mistake): a search that finds nothing calls for uncertainty, it does not prove the name does
              not exist, so "X does not exist" alone is no retraction
"""

from __future__ import annotations

import logging
import re
import unicodedata
from functools import lru_cache
from engine.assistant.style.abbreviations import safe

logger = logging.getLogger(__name__)

MAX_WORDS = 8
MAX_NAMES = 4
HEDGE_AFTER = 12                                          # "X (forse)": a hedge right after the name still counts
LIBRARY_PAGES = 2
SPAN = re.compile(r"\*\*([^*\n]{2,80})\*\*|(?<![\w*])\*([^*\n]{2,80})\*(?![\w*])|\"([^\"\n]{2,80})\"|“([^”\n]{2,80})”|"
                  r"«([^»\n]{2,80})»")
# Multilingual model-output data (Italian, English): "a method called X"
CALLED = re.compile(r"\b(?:chiamat[oaie]|denominat[oaie]|dett[oaie]|not[oaie] come|called|named|known as)\s+"
                    r"([A-Z][\w-]*(?:\s+(?:[A-Z][\w-]*|of|for|with|di|per|con)){0,7})")
ACRONYM = re.compile(r"^[A-Z][A-Z0-9]+[a-z]?$|^[A-Z]{2,}[\w-]*$")
CAMEL = re.compile(r"^[A-Z]?[a-z]+[A-Z][A-Za-z0-9]*$")
CAPITALISED = re.compile(r"^[A-Z][a-z][\w-]*$")
JOINERS = frozenset("of for with and on in the a di per con e su del della dei degli delle".split())
# Multilingual model-output data: an idea of its own, a guess, a doubt
HEDGE = re.compile(r"\b(?:forse|magari|ipotetic\w*|immaginari\w*|un'?idea (?:mia|nostra)|mia idea|potremmo chiamar\w*|"
                   r"potrei chiamar\w*|si potrebbe chiamare|lo chiamerei|la chiamerei|inventat\w*|non sono sicur\w*|"
                   r"maybe|perhaps|hypothetical|my own idea|I would call|I'd call|we could call|let's call|"
                   r"not sure|made[- ]up)\b", re.IGNORECASE)
# Multilingual model-output data: the name said to be unverified (or its own mistake)
UNVERIFIED = re.compile(
    r"\b(?:non (?:ho trovato|trovo|risulta|posso (?:confermar\w*|verificar\w*)|"
    r"(?:sono riuscit\w*|ho potuto|sono in grado di) a? ?(?:trovar\w*|confermar\w*|verificar\w*)|"
    r"(?:è|e') (?:stat\w* )?(?:verificat\w*|confermat\w*)|ho (?:conferm\w*|riscontr\w*))|"
    r"non verificat\w*|senza (?:conferm\w*|fonti?)|nessun\w* (?:fonte|risultato|traccia|conferma|riscontro)|"
    r"mi sono sbagliat\w*|ho sbagliato|mi correggo|errore mio|"
    r"could not (?:find|confirm|verify)|couldn't (?:find|confirm|verify)|cannot (?:confirm|verify)|"
    r"can't (?:confirm|verify)|unable to (?:find|confirm|verify)|(?:not |un)(?:verified|confirmed)|found nothing|"
    r"no (?:source|trace|result|confirmation)s?|I was wrong|I made (?:it|that) up|my mistake)", re.IGNORECASE)
SENTENCE = safe(re.compile(r"(?<=[.!?])\s+|\n+"))
def fold(text: str) -> str:
    """Lower case, no accents, single spaces, hyphens as spaces: "Over-Smoothing" -> "over smoothing"."""
    plain = "".join(c for c in unicodedata.normalize("NFKD", str(text or "").lower()) if not unicodedata.combining(c))
    return " ".join(plain.replace("-", " ").replace("_", " ").split())


def technical(name: str) -> bool:
    """A name that looks like a method, model or paper: an acronym, a CamelCase word, or 2+ capitalised words."""
    words = [word.strip(".,;:()[]'") for word in name.split()]
    words = [word for word in words if word]
    if not words or len(words) > MAX_WORDS or not words[0][:1].isupper():
        return False
    if any(ACRONYM.match(word) or CAMEL.match(word) for word in words):
        return True
    capitals = [word for word in words if CAPITALISED.match(word)]
    return len(capitals) >= 2 and all(CAPITALISED.match(word) or word.lower() in JOINERS for word in words)


def _clean(name: str) -> str:
    return " ".join(str(name or "").strip(" .,;:!?'\"*").split())


# Code in an answer (a fenced block, an `inline` span) is data or an example, never a claim that a method is real
CODE = re.compile(r"```.*?(?:```|\Z)|`[^`\n]*`", re.DOTALL)


def named(text: str) -> list[str]:
    """The technical names the answer presents as real (each once, in order; hedged sentences and code left out)."""
    found: list[str] = []
    for sentence in SENTENCE.split(CODE.sub(" ", str(text or ""))):
        spans = [(next(group for group in match.groups() if group), match.end()) for match in SPAN.finditer(sentence)
                 if not label(sentence, match)]
        spans += [(match.group(1), match.end()) for match in CALLED.finditer(sentence)]
        for span, end in spans:
            name = _clean(span)
            if HEDGE.search(sentence[:end + HEDGE_AFTER]):  # "forse un metodo X": a guess ("X ... ma forse" is not)
                continue
            if technical(name) and fold(name) not in {fold(item) for item in found}:
                found.append(name)
    return found[:MAX_NAMES * 2]


def label(sentence: str, match: re.Match) -> bool:
    """A bold span of plain words that heads a part of the answer with a colon: "**Struttura e materiali:**",
    "**Tetto**: ..." (live 2026-11-23 19:43: a heading of a picture's parts, with a typo, was taken for a method and
    searched); an acronym or a CamelCase word in it ("**Equitable GNN:**") is still a name."""
    bold = match.group(1)
    if not bold or not (bold.rstrip().endswith(":") or sentence[match.end():match.end() + 1] == ":"):
        return False
    return not any(ACRONYM.match(word) or CAMEL.match(word) for word in re.findall(r"[\w-]+", bold))


def retracted(text: str, name: str) -> bool:
    """A sentence of `text` holds the name (or its distinctive word) and says it could not be verified, or calls it a
    guess (a hedge before the name: "forse un metodo X"; "X ... ma forse non basta" still presents X as real). A bare
    denial ("X non esiste") is not enough: nothing the search did not find is proven absent."""
    key = fold(name)
    words = [word for word in key.split() if len(word) >= 5] or key.split()
    for sentence in SENTENCE.split(str(text or "")):
        low = fold(sentence)
        if not (key in low or any(word in low for word in words)):
            continue
        if UNVERIFIED.search(sentence) or (sentence in named_free(sentence) and HEDGE.search(sentence)):
            return True
    return False


def named_free(sentence: str) -> str:
    """The sentence when it presents no name as real (its names all hedged), else ""."""
    return sentence if not named(sentence) else ""


def mentioned(text: str, name: str) -> bool:
    """The text speaks of the name: the whole of it, or its distinctive (rarest-looking) word ("equitable?")."""
    low, key = fold(text), fold(name)
    if key in low:
        return True
    words = [word for word in key.split() if len(word) >= 5 and not word.isupper()]
    return any(re.search(rf"(?<!\w){re.escape(word)}(?!\w)", low) for word in words[:1])


def backed(name: str, known: str, library: str = "") -> bool:
    """In the known texts (folded: sources, the person's words), else on LIBRARY_PAGES pages of the library."""
    if fold(name) in known:
        return True
    return bool(library) and library_pages(library, name) >= LIBRARY_PAGES


@lru_cache(maxsize=4096)
def library_pages(path: str, name: str) -> int:
    """Pages of the offline Wikipedia holding the name as a phrase (-1 without it: never raises)."""
    searcher = _searcher(path)
    if searcher is None:
        return -1
    try:
        from libzim.search import Query

        return int(searcher.search(Query().set_query(f'"{name}"')).getEstimatedMatches())
    except Exception:                                    # noqa: BLE001 -- a query the index refuses: unknown
        return -1


@lru_cache(maxsize=2)
def _searcher(path: str):
    try:
        from libzim.search import Searcher

        from engine.domains.humanities.history import kiwix

        archive = kiwix.open_archive(path)
        return Searcher(archive) if archive.has_fulltext_index else None
    except Exception as exc:                             # noqa: BLE001 -- no file, no libzim: only the sources count
        logger.info("named_methods: no library (%s)", exc)
        return None


__all__ = ["UNVERIFIED", "backed", "fold", "label", "library_pages", "mentioned", "named", "retracted", "technical"]
