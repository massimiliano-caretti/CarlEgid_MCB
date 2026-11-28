"""
English weekday and month names in an Italian sentence, made Italian (their talk of 22 November 2026, 18:48: "questa
chiacchierata serena su Sunday", "godiamoci questo Sunday 22 novembre"). The cause was the talk's prompt, which wrote
the day in English ("It is now Sunday 22 November 2026"): calendar_names now writes every prompt's date in the turn's
language. This is the net for any date that still comes in English, from a note or the model's own habit.

  italian(text)   in each sentence that is Italian (ITALIAN_MIN of its function words, more than its English ones): a
                  weekday name ("Sunday", "sunday") becomes the Italian one in lower case, its determiner agreeing
                  ("questo Sunday" -> "questa domenica", "il Monday" stays "il lunedì") and the English "on" calqued
                  as "su" said "di" ("su Sunday" -> "di domenica"); a month name only next to a day number ("22
                  November", "November 22" -> "22 novembre"). Never inside quotes or code, nor in a run of
                  capitalised words, a title or a name ("Black Friday", "Sunday Times", "Bloody Sunday").

The capitalised English names were never caught: talk_words.english_words reads lower-case words only (a capital is
a name). Pure text, no model.
"""

from __future__ import annotations

import re

from engine.core.awareness.calendar_names import MONTHS, WEEKDAYS
from engine.assistant.style.abbreviations import safe

SHOWN = re.compile(r"```.*?```|`[^`\n]*`|\"[^\"\n]*\"|“[^”\n]*”|«[^»\n]*»", re.DOTALL)
SENTENCE = safe(re.compile(r"[^.!?\n]+[.!?]*\n?|\n"))
ITALIAN = set("il lo la gli le un una di del della che è non per con sono ho hai mi ti ma anche come questo questa "
              "mio mia tuo tua io tu noi ci si nel nella sei sto oggi te buon buona in senza e da su lui lei".split())
ENGLISH = set("the a an and is are i you to of my your have has this that with how what was it be so me we our "
              "on at".split())
ITALIAN_MIN = 2
DAYS = {name.lower(): index for index, name in enumerate(WEEKDAYS["en"])}
MONTH_INDEX = {name.lower(): index for index, name in enumerate(MONTHS["en"])}
DAY = re.compile(r"(?<![\w'’])(?P<head>(?:(?P<det>[A-Za-zà-ù]+)\s+)?)(?P<day>" + "|".join(DAYS) + r")(?![\w'’])",
                 re.IGNORECASE)
MONTH = re.compile(r"(?<![\w'’])(?:(?P<before>\d{1,2})(?:st|nd|rd|th)?\s+(?P<month>" + "|".join(MONTH_INDEX) +
                   r")|(?P<month2>" + "|".join(MONTH_INDEX) + r")\s+(?P<after>\d{1,2})(?:st|nd|rd|th)?)(?![\w'’])",
                   re.IGNORECASE)
TO_FEMININE = {"questo": "questa", "il": "la", "lo": "la", "un": "una", "quel": "quella", "buon": "buona",
               "del": "della", "al": "alla", "nel": "nella", "dal": "dalla", "sul": "sulla", "nessun": "nessuna"}
TO_MASCULINE = {feminine: masculine for masculine, feminine in TO_FEMININE.items() if masculine not in ("lo",)}
SUNDAY = 6                                        # "la domenica"; every other day "il"


def _cased(like: str, word: str) -> str:
    return word[:1].upper() + word[1:] if like[:1].isupper() else word


def _italian_sentence(sentence: str) -> bool:
    words = re.findall(r"[a-zà-ù']+", sentence.lower())
    italian, english = sum(word in ITALIAN for word in words), sum(word in ENGLISH for word in words)
    return italian >= ITALIAN_MIN and italian > english


def _titled(sentence: str, start: int, end: int) -> bool:
    """The name sits in a run of capitalised words ("Black Friday", "Sunday Times"): a title or a name, kept."""
    from engine.assistant.style.italian_words import english_only, known

    before = re.search(r"([A-ZÀ-Ý][\w'’]*)\s+$", sentence[:start])
    opening = before is not None and sentence[:before.start()].strip()[-1:] in ("", ".", "!", "?", ":", ";") \
        and bool(known(before.group(1).lower())) and not english_only(before.group(1).lower())       # "Buon Sunday": a capital of its place; "Bloody Sunday": a title
    after = re.match(r"\s+[A-ZÀ-Ý][a-zà-ÿ]", sentence[end:])
    return bool(sentence[start:end][:1].isupper() and (after or (before and not opening)))


def _day(sentence: str):
    def italian_day(match: re.Match) -> str:
        if _titled(sentence, match.start("day"), match.end("day")):
            return match.group(0)
        index = DAYS[match.group("day").lower()]
        word = WEEKDAYS["it"][index]
        det = match.group("det") or ""
        head = match.group("head")
        table = TO_FEMININE if index == SUNDAY else TO_MASCULINE
        if det.lower() == "su":                       # the English "on Sunday": "di domenica"
            head = _cased(det, "di") + head[len(det):]
        elif det.lower() in table:
            head = _cased(det, table[det.lower()]) + head[len(det):]
        sentence_start = not sentence[:match.start()].strip() and not det
        return head + (_cased(match.group("day"), word) if sentence_start else word)
    return italian_day


def _month(match: re.Match) -> str:
    name = match.group("month") or match.group("month2")
    word = MONTHS["it"][MONTH_INDEX[name.lower()]]
    return f"{match.group('before')} {word}" if match.group("before") else f"{match.group('after')} {word}"


def _fixed(part: str) -> str:
    out = []
    for found in SENTENCE.finditer(part):
        sentence = found.group(0)
        if _italian_sentence(sentence):
            sentence = DAY.sub(_day(sentence), sentence) if DAY.search(sentence) else sentence
            sentence = MONTH.sub(_month, sentence) if MONTH.search(sentence) else sentence
        out.append(sentence)
    return "".join(out) if out else part


def italian(text: str) -> str:
    """The text with the English weekday and month names of its Italian sentences made Italian (see the docstring)."""
    if not text or not (DAY.search(text) or MONTH.search(text)):
        return text
    parts, last = [], 0
    for shown in SHOWN.finditer(text):
        parts += [_fixed(text[last:shown.start()]), shown.group(0)]
        last = shown.end()
    parts.append(_fixed(text[last:]))
    return "".join(parts)


__all__ = ["italian"]
