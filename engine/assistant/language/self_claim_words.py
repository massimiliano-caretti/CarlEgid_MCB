"""
The cue phrases an answer uses to say what it DID or will do (a search started, a search promised) and the reader of
every cue list, in every language of the interface. Read by the harness checks, the corrections and the sentence
splitters. Pure: no I/O beyond reading the language catalogs once.

MULTILINGUAL THROUGH THE CATALOGS (never Italian / English only)
  Every cue list is ONE marked English string of phrases separated by "|" (mark(): scripts/i18n/extract_i18n.py collects
  it into interface/i18n/keys.json); each language catalog (interface/i18n/<code>.json) translates it into that
  language's phrases, also separated by "|". A cue list is the union of the English phrases and of every catalog's: an
  answer may be written in any language, whatever the interface's. A catalog without the key adds nothing (the English
  phrases still hold).
  Phrase syntax: words separated by spaces (any run of white space matches), a final "*" = a word prefix
  ("surriscald*"); the match is case-insensitive, on word boundaries for alphabetic scripts and as a plain
  substring for Chinese and Japanese.

The lists are FIRST-PERSON phrases ("ho cercato", "I searched"): a general statement ("people search online") never
contains one.
"""

from __future__ import annotations

import re
import threading
from functools import lru_cache

from engine.core.i18n import catalog_codes, cue_list, mark
from engine.assistant.style.abbreviations import safe

SEPARATOR = "|"

# An action the answer says it started in this turn: true only when a tool of that kind ran in the turn
SEARCH_STARTED = mark(
    "i started a search|i've started a search|i have started a search|i launched a search|i've launched a search|"
    "i have launched a search|i activated a search|i've activated a search|i have activated a search|i ran a search|"
    "i've run a search|i have run a search|i did a search|i've done a search|i have done a search|i searched|"
    "i've searched|i have searched|i've been searching|i'm searching|i am searching|i looked it up|i've looked it up|"
    "i'm looking it up|i am looking it up|i looked online|i've looked online|i checked online|i've checked online|"
    "i searched online|i've searched online")
# A search promised for now in a final answer that ends the turn, with no call: engine/agents/loop/harness_search.py
SEARCH_PROMISED = mark("i will search|i'll search|i will use web_search|i'll use web_search|i will look it up|"
                       "i'll look it up|let me search|let me look it up|i will look for|i'll look for|"
                       "i'm going to search|i am going to search")
SEARCH_NEXT = mark("to|a way|the right words|the words")   # "I'm searching TO understand": an effort, not a search
# The tools that do a search (names are English identifiers): a web or document search, a news or wiki read, a page
# fetch, a browser, a delegated agent
SEARCH_TOOL = re.compile(r"search|wiki|news|fetch|brows|research|lookup|look_at|find|delegate")
NEGATION = mark("not|never|no|don't|didn't|haven't|hasn't|won't|can't|cannot|nothing|neither|nor|without")


# a decimal point is no sentence end ("96.5 °C", "7.5 ore": review 2026-10-28)
SENTENCE = safe(re.compile(r"(?:[^.!?…。！？\n]|(?<=\d)\.(?=\d))+[.!?…。！？]*"))
CLAUSE_BREAK = re.compile(r"[,;:()\-–—]")
NEGATION_WINDOW = 30          # a negation this close before a phrase, in its clause, makes it a denial


def normalized(text: str) -> str:
    """Lower case, typographic apostrophes as ASCII, the same length (the offsets of a match hold)."""
    return (text or "").replace("’", "'").replace("‘", "'").replace("`", "'").lower()


@lru_cache(maxsize=128)
def phrases(key: str | tuple[str, ...]) -> tuple[str, ...]:
    """The phrases of one cue list (or of a tuple of them): the English ones and every catalog's translation."""
    found: list[str] = []
    for one in key if isinstance(key, tuple) else (key,):
        for source in (one, *(cue_list(code, one) for code in catalog_codes())):
            for phrase in str(source or "").split(SEPARATOR):
                phrase = " ".join(normalized(phrase).split())
                if phrase and phrase not in found:
                    found.append(phrase)
    return tuple(found)


def _alphabetic(char: str) -> bool:
    """A letter of a script written with spaces between words (Chinese and Japanese are not)."""
    return char.isalnum() and not ("⺀" <= char <= "鿿" or "぀" <= char <= "ヿ"
                                   or "가" <= char <= "힯" or "豈" <= char <= "﫿")


class _Node(dict):
    """A word trie: children by word; `exact` / `prefix` = a phrase ends here (`prefix`: its last word is a stem)."""
    exact = False
    prefix = False


def _branches(node: _Node) -> str:
    """The regex of a node's children, longest words first: each word, then its continuations, then its endings."""
    parts = []
    for word in sorted(node, key=len, reverse=True):
        child = node[word]
        options = [r"\s+" + _branches(child)] if child else []
        if child.prefix:
            options.append(r"\w*")
        if child.exact:
            options.append(r"(?!\w)" if _alphabetic(word[-1]) else "")
        parts.append(re.escape(word) + (options[0] if len(options) == 1 else f"(?:{'|'.join(options)})"))
    return parts[0] if len(parts) == 1 else f"(?:{'|'.join(parts)})"


@lru_cache(maxsize=256)
def pattern(key: str | tuple[str, ...]) -> re.Pattern:
    """
    One compiled pattern of a cue list, as a word trie: the phrases that share their first words are tried once
    (measured 2026-10-27: the flat alternation took 1.1 s on an answer of 11 480 characters, on the event loop).
    The same matches as a flat alternation wherever the longer of two phrases is also the one with more words.
    """
    roots = {True: _Node(), False: _Node()}            # phrases that start with a letter (boundary before) or not
    for phrase in {phrase for phrase in phrases(key) if phrase.rstrip("*")}:
        stem = phrase.endswith("*")
        words = phrase.rstrip("*").split()
        node = roots[_alphabetic(words[0][0])]
        for word in words:
            node = node.setdefault(word, _Node())
        if stem:
            node.prefix = True
        else:
            node.exact = True
    parts = ([r"(?<!\w)" + _branches(roots[True])] if roots[True] else []) + (
        [_branches(roots[False])] if roots[False] else [])
    return re.compile("|".join(parts)) if parts else re.compile(r"(?!x)x")


_WORD = re.compile(r"\w+")
_TOKENS = threading.local()                  # the last text's words, per thread (the check may run in a worker)


@lru_cache(maxsize=512)
def _gate(key: str | tuple[str, ...]) -> tuple[frozenset, tuple[str, ...]]:
    """The first words of a cue list's phrases: plain words as a set, the rest (stems, words with marks) as
    substrings. A phrase can match only where its first word is (the patterns hold word boundaries)."""
    plain, others = set(), []
    for phrase in phrases(key):
        stem, body = phrase.endswith("*"), phrase.rstrip("*").split()
        if not body:
            continue
        first = body[0]
        if _WORD.fullmatch(first) and not (stem and len(body) == 1) and all(_alphabetic(char) for char in first):
            plain.add(first)                          # a script without spaces (Chinese, Japanese): a substring
        else:
            others.append(first)
    return frozenset(plain), tuple(others)


def _tokens(text: str) -> set:
    if getattr(_TOKENS, "text", None) is not text:
        _TOKENS.text, _TOKENS.words = text, set(_WORD.findall(text))
    return _TOKENS.words


def find(key: str | tuple[str, ...], text: str) -> list[re.Match]:
    """Every match of a cue list in a normalized text. A text holding none of the first words of its phrases is
    answered without the regex (measured 2026-10-28 on 769 real answers: 80% of the calls skipped, the same claims;
    the whole check about 28% faster)."""
    plain, others = _gate(key)
    if plain.isdisjoint(_tokens(text)) and not any(first in text for first in others):
        return []
    return list(pattern(key).finditer(text))


# French "ne" / "n'" are also the Italian pronoun ("ne ho composto uno", "ce n'è"): French denials still carry "pas",
# "jamais", "rien" (review 2026-10-28)
NOT_NEGATIONS = frozenset({"ne", "n'"})


def negated(text: str, start: int) -> bool:
    """A negation in the clause just before `start` (the phrase is a denial, not a claim). Searched in the whole text
    from the clause start, so a word the window cuts ("so|no") is never a word of its own (review 2026-10-28)."""
    low = max(0, start - NEGATION_WINDOW)
    breaks = [found.end() for found in CLAUSE_BREAK.finditer(text, low, start)]
    begin = breaks[-1] if breaks else low
    return any(found.group(0).strip() not in NOT_NEGATIONS for found in pattern(NEGATION).finditer(text, begin, start))


def followed_by(key: str, text: str, end: int) -> bool:
    """The words right after a match are one of a cue list ("I don't sleep WELL", "happy TO help")."""
    rest = text[end:end + 24].lstrip(" '\"")
    found = pattern(key).match(rest)
    return found is not None


def sentences(text: str) -> list[tuple[int, int]]:
    """The (start, end) of every sentence of a text (a line break also ends one; never inside an open bracket)."""
    from engine.assistant.style.sentence_cut import whole

    return whole(text or "", [(match.start(), match.end()) for match in SENTENCE.finditer(text or "") if match.group(0).strip()])


__all__ = ["SEARCH_STARTED", "SEARCH_PROMISED", "SEARCH_NEXT", "SEARCH_TOOL", "NEGATION", "normalized", "phrases",
           "pattern", "find", "negated", "followed_by", "sentences"]
