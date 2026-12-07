"""
A real word with the wrong meaning (TODO_LIST P36; its switch went with the retired personality settings): a talk
line placed a famous "vignetta" in Basel where the afternoon sun lights the rows of vines (a live talk): "vignetta" is
a word, so the dictionary check (non_words.py) passes it, but the vineyard ("vigneto") is what the sentence means.

Research (real-word errors, "malapropisms"): Hirst & Budanitsky 2005 flag a word that is not cohesive with its context
while a spelling variant of it would be; Golding & Roth 1999 decide between the words of a confusion set from the
context words around them; Lapata & Keller 2005 show plain co-occurrence counts of a large corpus do this well; Fay &
Cutler 1977: a malapropism keeps the target's beginning, its length and its word class. Here the corpus is the
offline Wikipedia (history.zim_path, its full-text index: stemmed, so "vigneti" counts as "vigneto"), no model.

Stage one, the dictionary (no library read): a noun of MIN_LETTERS or more (a Hunspell headword with a NOUN flag),
lower case, outside quotes; its confusables are the other noun headwords with the same first PREFIX letters, at most
EDITS edits away (one for a short word), never a gender or number of the same word.
Stage two, the library: both words in MIN_PAGES..COMMON pages, within FREQ times of each other (a slip is a word of
about the same use). The context is the line's topical words (lower case, at most TOPICAL pages: a name or a common
word says nothing of a meaning), the CONTEXT nearest. For each context word c the gain is log P(c | other) - log
P(c | word), P(c | x) = (pages with x and c + 1) / (pages with x + 1); the median gain is taken off (a longer, more
general page favours every word alike). The other word is the better one when one gain reaches STRONG, with c in at
least ASSOCIATE of its pages, and SUPPORT gains reach FAVOUR. Measured on the live talks and chats: see TODO_LIST P36.
Counts are cached; a line is checked within BUDGET_S. Without a ZIM, libzim or the dictionary: nothing (never raises).
"""

from __future__ import annotations

import logging
import math
import re
import time
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

logger = logging.getLogger(__name__)

MIN_LETTERS = 6
PREFIX = 4                     # a malapropism keeps the word's beginning (Fay & Cutler 1977)
EDITS, LONG = 2, 7             # edits from the word's headword to a confusable (1 under LONG letters)
NOUN = set("OQSR")             # it_IT flags of the noun headwords (vigneto/O, vignetta/Q, compagine/S, chiesa/QR)
MAX_CANDIDATES = 6
CONTEXT = 12                   # context words, the nearest topical ones of the line
TOPICAL = 60_000               # a context word in more pages says nothing of a meaning (2 % of the library)
COMMON = 150_000               # a word this common is never the slip checked (its pairs are slow to count)
MIN_PAGES = 200                # both words this common: a rare word's counts are noise
FREQ = 10                      # the two words' pages within this factor
STRONG = math.log(15)          # one context word's gain, the median taken off
ASSOCIATE = 0.02               # ... and that word in this share of the better word's pages
FAVOUR, SUPPORT = math.log(3), 2
BUDGET_S = 1.0                 # a line's library time at most (cold pages); cached counts take microseconds
MAX_NAMED = 3
QUOTED = re.compile(r"\"[^\"]*\"|“[^”]*”|«[^»]*»|`[^`]*`|https?://\S+")
WORD = re.compile(r"[A-Za-zÀ-ÿ]+")            # an apostrophe splits the words ("dell'anfiteatro")
STOP = set("""
abbiamo adesso allora altra altre altri altro anche ancora avere aveva avevo bella bello bene come cosa così credo
dalla dalle davvero degli della delle dello detto dire dopo dove essere fammi forse fatto molto nella nelle nello
niente nostra nostro nulla ogni penso perché però poco prima proprio qualche qualcosa quale quali quando quanto quasi
quella quelle quelli quello questa queste questi questo sempre sento siamo siete sono stata stato stesso stessa sulla
sullo tanto tempo tutta tutte tutti tutto vero vicino vicina volta volte vorrei insieme invece magari mentre modo
oggi parte posso puoi alla alle allo dell della nell nella sull sulla dall dalla quel""".split())
DICTIONARY = ("/usr/share/hunspell/it_IT.dic", "/usr/share/myspell/it_IT.dic")
LIBRARY: dict = {"path": "", "searcher": None, "failed": False}


@dataclass(frozen=True)
class Misuse:
    start: int
    end: int
    word: str
    better: str


def configure(zim_path: str) -> None:
    """The offline Wikipedia (a Kiwix ZIM with a full-text index) the counts come from; "" = none, nothing found."""
    if str(zim_path or "").strip() != LIBRARY["path"]:
        LIBRARY.update(path=str(zim_path or "").strip(), searcher=None, failed=False)
        _count.cache_clear()
        _misused.cache_clear()


def _searcher():
    if LIBRARY["searcher"] is None and LIBRARY["path"] and not LIBRARY["failed"]:
        try:
            from libzim.search import Searcher

            from engine.domains.humanities.history import kiwix

            archive = kiwix.open_archive(LIBRARY["path"])
            LIBRARY["searcher"] = Searcher(archive) if archive.has_fulltext_index else None
            LIBRARY["failed"] = LIBRARY["searcher"] is None
        except Exception as exc:                       # noqa: BLE001 -- no file, no libzim: the check is silent
            logger.info("word_sense: no library (%s)", exc)
            LIBRARY["failed"] = True
    return LIBRARY["searcher"]


def pages(query: str) -> int:
    """The library's (estimated) count of pages holding every word of `query`; -1 without a library."""
    return _count(query)


@lru_cache(maxsize=262144)
def _count(query: str) -> int:
    searcher = _searcher()
    if searcher is None:
        return -1
    try:
        from libzim.search import Query

        return int(searcher.search(Query().set_query(query)).getEstimatedMatches())
    except Exception:                                  # noqa: BLE001
        return -1


# -- stage one: the dictionary ------------------------------------------------------------------------------------------
@lru_cache(maxsize=1)
def _headwords() -> dict[str, tuple[str, ...]]:
    """The dictionary's lower-case noun headwords of MIN_LETTERS - 1 or more, by their first PREFIX letters."""
    buckets: dict[str, list[str]] = {}
    for path in DICTIONARY:
        if Path(path).is_file():
            for line in Path(path).read_text(encoding="utf-8", errors="replace").splitlines()[1:]:
                word, _, flags = line.split("\t", 1)[0].strip().partition("/")
                if len(word) >= MIN_LETTERS - 1 and word.isalpha() and word.islower() and flags[:1] in NOUN:
                    buckets.setdefault(word[:PREFIX], []).append(word)
            break
    return {key: tuple(dict.fromkeys(words)) for key, words in buckets.items()}


def _distance(a: str, b: str, limit: int) -> int:
    """Edits (Damerau: an adjacent swap is one) from a to b, limit + 1 when more."""
    if abs(len(a) - len(b)) > limit:
        return limit + 1
    before, row = None, list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        current = [i] + [0] * len(b)
        for j, cb in enumerate(b, 1):
            current[j] = min(row[j] + 1, current[j - 1] + 1, row[j - 1] + (ca != cb))
            if before is not None and i > 1 and j > 1 and ca == b[j - 2] and a[i - 2] == cb:
                current[j] = min(current[j], before[j - 2] + 1)
        if min(current) > limit:
            return limit + 1
        before, row = row, current
    return row[-1]


@lru_cache(maxsize=8192)
def stems(word: str) -> frozenset[str]:
    """The headwords `word` is a form of (itself when it is one): Hunspell's suffix rules taken back."""
    from engine.assistant.style.italian_words import _load

    dictionary = _load()[0]
    if dictionary is None:
        return frozenset()
    found = {word} if word in dictionary.words else set()
    for size in range(1, len(word) + 1):
        for flag, strip, condition in dictionary.rules["SFX"].get(word[size:] if size < len(word) else "", ()):
            base = word[:size] + strip
            if flag in dictionary.words.get(base, "") and condition.search(base):
                found.add(base)
    return frozenset(found)


def _variant(a: str, b: str) -> bool:
    """One word's gender or number ("amico" / "amica") or a word made from it by a suffix of a syllable or more
    ("maratona" / "maratoneta", live: "una maratona mentale"): the same meaning's field, never a confusable."""
    short, long = sorted((a, b), key=len)
    return a[:-1] == b[:-1] or a[:-2] == b[:-2] and len(a) == len(b) and a[-2:] in ("co", "go") and \
        b[-2:] in ("ca", "ga") or len(long) - len(short) >= 2 and long.startswith(short[:-1])


@lru_cache(maxsize=8192)
def confusables(word: str) -> tuple[str, ...]:
    """Other nouns a slip of the noun `word` could have meant: same beginning, one or two edits, not its own forms."""
    from engine.assistant.style.italian_words import _load

    dictionary = _load()[0]
    own = stems(word)
    nouns = sorted(base for base in own if dictionary is not None and dictionary.words.get(base, "")[:1] in NOUN)
    found: dict[str, None] = {}
    for other in _headwords().get(word[:PREFIX], ()) if nouns else ():
        if other in own or other == word or any(_variant(other, base) for base in own | {word}):
            continue
        if any(_distance(base, other, EDITS if len(base) >= LONG else 1) <= (EDITS if len(base) >= LONG else 1)
               for base in nouns):
            found[other] = None
    return tuple(found)[:MAX_CANDIDATES]


# -- stage two: the library ---------------------------------------------------------------------------------------------
def _context(words: list[tuple[int, str, bool]], index: int) -> list[str]:
    """The line's lower-case words nearest the word, function words and names left out (by distance)."""
    near = sorted((abs(position - index), word) for position, (_, word, lower) in enumerate(words)
                  if position != index and lower and len(word) >= 4 and word not in STOP and word != words[index][1])
    return list(dict.fromkeys(word for _, word in near))


def gains(word: str, other: str, context: list[str]) -> list[float]:
    """log P(c | other) - log P(c | word) for each context word, the median taken off."""
    own, total = pages(word) + 1, pages(other) + 1
    raw = [math.log((pages(f"{other} {c}") + 1) / total) - math.log((pages(f"{word} {c}") + 1) / own) for c in context]
    middle = sorted(raw)[len(raw) // 2] if raw else 0.0
    return [gain - middle for gain in raw]


def better_word(word: str, context: list[str], deadline: float = math.inf) -> str:
    """The confusable the context fits clearly better than `word`, "" when none (or no library)."""
    candidates = confusables(word)
    own = pages(word) if candidates else -1
    if not MIN_PAGES <= own <= COMMON:
        return ""
    candidates = [other for other in candidates if MIN_PAGES <= pages(other) <= COMMON and
                  own / FREQ <= pages(other) <= own * FREQ]
    if not candidates:
        return ""
    near = []
    for c in context:
        if MIN_PAGES <= pages(c) <= TOPICAL:
            near.append(c)
        if len(near) >= CONTEXT or time.monotonic() > deadline:
            break
    best, score = "", -math.inf
    for other in candidates if len(near) >= SUPPORT else ():
        if time.monotonic() > deadline:
            break
        found = gains(word, other, near)
        strongest = max(range(len(found)), key=found.__getitem__)
        if found[strongest] >= STRONG and pages(f"{other} {near[strongest]}") >= ASSOCIATE * pages(other) and \
                sum(gain >= FAVOUR for gain in found) >= SUPPORT and sum(found) > score:
            best, score = other, sum(found)
    return best


def misused(text: str) -> list[Misuse]:
    """The nouns of an Italian line whose context means another, near noun (none without a library); a line is
    checked once (the host checks it off the event loop first, then its voice check finds it here)."""
    return list(_misused(str(text or ""), LIBRARY["path"])) if _searcher() is not None else []


@lru_cache(maxsize=256)
def _misused(text: str, library: str) -> tuple[Misuse, ...]:
    deadline = time.monotonic() + BUDGET_S
    plain = QUOTED.sub(lambda match: " " * len(match.group(0)), str(text or ""))
    words = [(match.start(), match.group(0).lower(), match.group(0)[:1].islower()) for match in WORD.finditer(plain)]
    out = []
    for index, (start, word, lower) in enumerate(words):
        if len(word) < MIN_LETTERS or not lower or word in STOP or not confusables(word):
            continue
        if time.monotonic() > deadline:
            logger.info("word_sense: line checked in part (%.1f s)", BUDGET_S)
            break
        better = better_word(word, _context(words, index), deadline)
        if better:
            out.append(Misuse(start, start + len(word), word, better))
    return tuple(out)


def sentences(text: str, language: str = "it") -> list[tuple[int, int, str]]:
    """(start, end, named words) of each sentence of an Italian line holding a misused word (the whole line is its
    context: "... i filari ... il vino")."""
    if not str(language or "it").lower().startswith("it") or not LIBRARY["path"]:
        return []
    from engine.assistant.language.self_claim_words import SENTENCE

    spots = misused(text)
    out = []
    for sentence in SENTENCE.finditer(text or ""):
        inside = [spot for spot in spots if sentence.start() <= spot.start < sentence.end()]
        out += [(sentence.start(), sentence.end(), named(inside))] if inside else []
    return out


def found(text: str, language: str = "it") -> list[tuple[str, int, int]]:
    """("misused_word", start, end) of each sentence holding a misused word (talk_voice.found's form)."""
    return [("misused_word", start, end) for start, end, _ in sentences(text, language)]


def named(spots: list[Misuse]) -> str:
    """The words of a note: '"vignetta" (perhaps "vigneto")'."""
    return ", ".join(dict.fromkeys(f'"{spot.word}" (perhaps "{spot.better}")' for spot in spots[:MAX_NAMED]))


__all__ = ["LIBRARY", "Misuse", "better_word", "configure", "confusables", "found", "gains", "misused", "named", "sentences",
           "pages", "stems"]
