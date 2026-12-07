"""
The reading of ONE message of the situation model (engine/agents/virtual_context/situation.py, R15.1): its content
words and their crude stems, the key-fact score of a sentence, the names, and _read(), what a message says whatever
comes before or after it (the done / deferral / left-open / topic-shift / goal cues, the mood, and per sentence the
names, the score and the goal / request / question flags, or an assistant's promises).

PERF1 (1 December): _read and _text_stems are pure functions of their text, kept in LRU caches (MAX_READ messages):
a turn reads only its new messages (before, every turn re-read the whole chat: 230 ms at 896 messages, live).
situation.py re-exports every name here.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from datetime import datetime
from functools import lru_cache

from engine.agents.virtual_context import situation_words as words

WEIGHTS = {"remember": 3.0, "event": 1.5, "date": 1.5, "relation": 1.0, "time": 1.0, "name": 0.5, "first": 0.5}
MAX_NAME_SCORE = 1.0                    # names add at most this much
FACT_CHARS, ITEM_CHARS = 220, 160
MAX_READ = 4096                         # messages whose reading is kept (PERF1: a long chat read once, not every turn)
STEM_CHARS = 6                          # crude stem: the first letters of a word (see stems)
SENTENCE = re.compile(r"(?<=[.!?;])\s+|(?<=[。！？])|\n+")
TOKEN = re.compile(r"[^\W\d_][\w'-]*", re.UNICODE)
ELISION = re.compile(r"^\w{1,3}'")                # an elided article or pronoun: l', d', j', qu'
CAPITALISED = re.compile(r"(?<![\w'-])[A-ZÀ-ÖØ-ÞĀ-Ž][\w'-]+")


def sentences(text: str) -> list[str]:
    return [part.strip() for part in SENTENCE.split(text or "") if part and part.strip()]


def content_words(text: str) -> set[str]:
    """The words that carry content (no function word, no elided article: "l'appuntamento" -> "appuntamento")."""
    found = (ELISION.sub("", match.group(0).lower()) for match in TOKEN.finditer(text or ""))
    return {token for token in found if len(token) >= 3 and token not in words.STOP}


def stems(found: set[str]) -> set[str]:
    """A crude multilingual stem (the first STEM_CHARS letters): "chiamare" and "chiamato" are the same word here."""
    return {word[:STEM_CHARS] for word in found}


def _names(sentence: str) -> list[str]:
    """Capitalised words that do not start the sentence (people, places, firms): the who / where."""
    found = []
    for match in CAPITALISED.finditer(sentence):
        if match.start() == 0 or sentence[:match.start()].rstrip().endswith((":", ".", "!", "?", '"', "«")):
            continue
        name = match.group(0)
        if name.lower() not in words.STOP and not words.MONTHS_RE.fullmatch(name):
            found.append(name)
    return found


def score(sentence: str) -> float:
    """The key-fact score of a sentence of the person (see WEIGHTS)."""
    total = 0.0
    total += WEIGHTS["remember"] if words.REMEMBER_RE.search(sentence) else 0.0
    total += WEIGHTS["event"] if words.EVENTS_RE.search(sentence) else 0.0
    total += WEIGHTS["date"] if (words.MONTHS_RE.search(sentence) or words.DATE_DIGITS.search(sentence)) else 0.0
    total += WEIGHTS["relation"] if words.RELATIONS_RE.search(sentence) else 0.0
    total += WEIGHTS["time"] if words.TIME_DIGITS.search(sentence) else 0.0
    total += min(MAX_NAME_SCORE, WEIGHTS["name"] * len(_names(sentence)))
    total += WEIGHTS["first"] if words.FIRST_PERSON_RE.search(sentence) else 0.0
    return round(total, 2)


def _clip(text: str, limit: int) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[:limit - 1].rstrip() + "…"


def _seconds(at: str) -> float | None:
    try:
        return datetime.fromisoformat(at.replace("Z", "+00:00")).timestamp() if at else None
    except ValueError:
        return None


def _shares(item_words: set[str], other: set[str]) -> bool:
    """A later message is about the item: it shares at least a third of its content words (at least one)."""
    return _shares_stems(stems(item_words), stems(other))


def _shares_stems(item_stems: frozenset[str] | set[str], other_stems: frozenset[str] | set[str]) -> bool:
    return bool(item_stems) and len(item_stems & other_stems) >= max(1, math.ceil(len(item_stems) / 3))


@lru_cache(maxsize=MAX_READ)
def _text_stems(text: str) -> frozenset[str]:
    """The stems of a text's content words (an item's or a goal's text: compared with every later message)."""
    return frozenset(stems(content_words(text)))


def _affect(text: str) -> dict:
    try:
        from engine.domains.everyday.presence import tone
        return tone.affect_cues(text)
    except Exception:                            # the mood is a help: never breaks the record
        return {}


# -- reading one message (PERF1: a pure function of its role and words, cached) ------------------------------------

@dataclass(frozen=True)
class _Sentence:
    fact: str                            # the sentence clipped for a fact (FACT_CHARS)
    item: str                            # ...for a goal, a request, a question or a promise (ITEM_CHARS)
    names: tuple[str, ...]
    score: float
    goal: bool
    asked: bool
    question: bool


@dataclass(frozen=True)
class _Read:
    found: set[str]                      # content_words of the text (never changed by the readers)
    stems: frozenset[str]
    done: bool
    deferring: bool
    left_open: bool
    shift_cue: bool                      # an explicit change of topic in its first 60 characters
    goal: bool
    upset: float
    playful: float
    sentences: tuple[_Sentence, ...]     # the person's sentences; the assistant's promises only


@lru_cache(maxsize=MAX_READ)
def _read(role: str, text: str) -> _Read:
    """What one message says, whatever comes before or after it (build makes the model's state from these).

    Before PERF1 every turn re-read the whole chat: 230 ms a turn at 896 messages (live), most of it the cue and fact
    regular expressions of messages unchanged since the turn before.
    """
    found = content_words(text)
    user = role == "user"
    cues = _affect(text) if user else {}
    parts = []
    for sentence in sentences(text):
        if user:
            parts.append(_Sentence(_clip(sentence, FACT_CHARS), _clip(sentence, ITEM_CHARS), tuple(_names(sentence)),
                                   score(sentence), bool(words.GOALS_RE.search(sentence)),
                                   bool(words.ASKED_RE.search(sentence)), sentence.rstrip().endswith(("?", "？"))))
        elif words.promised(sentence):
            parts.append(_Sentence("", _clip(sentence, ITEM_CHARS), (), 0.0, False, False, False))
    return _Read(found, frozenset(stems(found)), bool(words.DONE_RE.search(text)),
                 bool(words.DEFERRALS_RE.search(text)), bool(user and words.LEFT_OPEN_RE.search(text)),
                 bool(user and words.SHIFTS_RE.search(text[:60])), bool(user and words.GOALS_RE.search(text)),
                 float(cues.get("upset") or 0), float(cues.get("playful") or 0), tuple(parts))
