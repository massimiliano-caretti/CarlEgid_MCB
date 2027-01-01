"""
Counts, statistics and writing goals of a text or a manuscript (engine/domains/arts/writing/manuscripts.py), all counted.

Per chapter and in total: words, characters with and without spaces, sentences, paragraphs, average and longest
sentence (words), dialogue share (characters inside « », “ ”, " " quotes or on lines opened by a dash — / –),
reading time (words / reading_wpm, default 230 words per minute), Italian "cartelle editoriali" (1,800 characters
with spaces each, the standard page of Italian publishing contracts), standard manuscript pages (250 words each).
Whole text: lexical variety (distinct words / words, on lower-cased words), the most repeated content words (common
words of Italian and English left out), and the chapters' length spread (the shortest and longest chapter, to spot
pacing problems).

Goals (goal()): words still to write for a target, the share done, and with a deadline the words per day needed from
today (both days included) — dates are real calendar dates, computed, never guessed.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass
from datetime import date

from engine.domains.arts.writing.manuscripts import Chapter
from engine.domains.arts.writing.text import STOPWORDS_EN, STOPWORDS_IT, paragraphs, sentences, words

CARTELLA_CHARS = 1800
PAGE_WORDS = 250
DEFAULT_WPM = 230
QUOTED = re.compile(r"«[^»]*»|“[^”]*”|\"[^\"\n]*\"")
DASH_LINE = re.compile(r"^\s*[—–]\s?.*$", re.MULTILINE)


@dataclass
class TextStats:
    title: str
    words: int
    characters: int
    characters_no_spaces: int
    sentences: int
    paragraphs: int
    average_sentence_words: float
    longest_sentence_words: int
    dialogue_share: float
    reading_minutes: float
    cartelle: float
    pages: float

    def to_dict(self) -> dict:
        return dict(self.__dict__)


def text_stats(text: str, title: str = "", reading_wpm: int = DEFAULT_WPM) -> TextStats:
    tokens = words(text)
    found = sentences(text)
    lengths = [len(words(sentence)) for sentence in found]
    dialogue = sum(len(match) for match in QUOTED.findall(text))
    dialogue += sum(len(line) for line in DASH_LINE.findall(text) if not QUOTED.search(line))
    characters = len(text)
    return TextStats(
        title=title, words=len(tokens), characters=characters,
        characters_no_spaces=len(re.sub(r"\s", "", text)), sentences=len(found), paragraphs=len(paragraphs(text)),
        average_sentence_words=round(sum(lengths) / len(lengths), 1) if lengths else 0.0,
        longest_sentence_words=max(lengths, default=0),
        dialogue_share=round(dialogue / characters, 3) if characters else 0.0,
        reading_minutes=round(len(tokens) / max(1, reading_wpm), 1),
        cartelle=round(characters / CARTELLA_CHARS, 2), pages=round(len(tokens) / PAGE_WORDS, 1))


def repeated_words(text: str, top: int = 15, min_letters: int = 4) -> list[tuple[str, int]]:
    counts = Counter(token.lower() for token in words(text) if len(token) >= min_letters)
    for stop in STOPWORDS_IT | STOPWORDS_EN:
        counts.pop(stop, None)
    return counts.most_common(top)


def manuscript_stats(chapters: list[Chapter], reading_wpm: int = DEFAULT_WPM) -> dict:
    """Totals, chapters and the whole-text measures."""
    whole = "\n\n".join(chapter.text for chapter in chapters)
    per_chapter = [text_stats(chapter.text, chapter.title, reading_wpm) for chapter in chapters]
    tokens = [token.lower() for token in words(whole)]
    lengths = [stat.words for stat in per_chapter if stat.words]
    spread = {}
    if lengths:
        mean = sum(lengths) / len(lengths)
        spread = {"shortest": min(per_chapter, key=lambda s: s.words if s.words else math.inf).title,
                  "longest": max(per_chapter, key=lambda s: s.words).title,
                  "mean_words": round(mean, 1),
                  "std_words": round(math.sqrt(sum((n - mean) ** 2 for n in lengths) / len(lengths)), 1)}
    return {"total": text_stats(whole, "total", reading_wpm).to_dict(),
            "chapters": [stat.to_dict() for stat in per_chapter],
            "lexical_variety": round(len(set(tokens)) / len(tokens), 3) if tokens else 0.0,
            "repeated_words": repeated_words(whole),
            "chapter_spread": spread}


def goal(current_words: int, target_words: int, deadline: date | None = None, today: date | None = None) -> dict:
    """Progress towards a word target; with a deadline, the words per day still needed."""
    if target_words <= 0:
        raise ValueError("the target must be a positive number of words")
    remaining = max(0, target_words - current_words)
    result = {"current_words": current_words, "target_words": target_words, "remaining_words": remaining,
              "percent_done": round(100 * min(current_words, target_words) / target_words, 1)}
    if deadline is not None:
        today = today or date.today()
        days = (deadline - today).days + 1                       # today and the deadline both count
        result["deadline"] = deadline.isoformat()
        result["days_left"] = max(0, days)
        if days <= 0:
            result["words_per_day"] = None
            result["note"] = "the deadline has passed"
        else:
            result["words_per_day"] = math.ceil(remaining / days)
    return result
