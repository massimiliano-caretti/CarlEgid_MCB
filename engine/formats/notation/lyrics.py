"""
Lyrics under the notes: several verses, syllables, hyphens, extenders (melismas) and elisions.

Every note holds one Syllable (or None) per verse in Note.verses (engine/formats/notation/model.py); Note.lyric keeps the
first verse as one token ("Hel-"), what the MIDI lyric events read. A note that only has Note.lyric (older readers,
the MIDI import) has that one verse: syllables_of() turns the token back into a Syllable.

The text of a verse (what create_score's JSON score gives per part, and the ABC w: lines) uses the ABC syntax:
  spaces       separate the notes' syllables (a word on each note)
  -            between the syllables of a word (Hap-py), each syllable on its own note; "--" or "- -" leaves the
               note after the hyphen without a syllable while the word goes on
  _            the previous syllable is held over this note too (a melisma, drawn as an extender line)
  *            this note has no syllable
  ~            joins two words on one note (an elision: "che~a" sung on one note, printed with an undertie)
  \\-          a real hyphen inside a syllable
  |            ignored (a bar line in an ABC w: line)

normalize() gives each syllable of a verse its place in its word (single, begin, middle, end) from the hyphens,
so a writer can print the right MusicXML <syllabic>, the hyphens of LilyPond (--) and ABC, and the MEI wordpos.
"""

from __future__ import annotations

import re
from dataclasses import replace

from engine.formats.notation.model import ELISION, Note, Part, Syllable

MAX_VERSES = 12
MAX_VERSE_CHARS = 4000


def syllables_of(note: Note) -> tuple[Syllable | None, ...]:
    """The syllable of each verse of the note (Note.verses, or the one verse of Note.lyric)."""
    if note.verses:
        return note.verses
    if note.lyric:
        token = note.lyric
        if token.endswith("-") and len(token) > 1:
            return (Syllable(token[:-1], "begin"),)
        return (Syllable(token),)
    return ()


def verse_count(notes) -> int:
    return max((len(syllables_of(n)) for n in notes), default=0)


def set_syllable(note: Note, verse: int, syllable: Syllable | None) -> None:
    """Puts a syllable on verse `verse` (1 = the first) of the note; Note.lyric follows verse 1."""
    if not 1 <= verse <= MAX_VERSES:
        return
    current = list(syllables_of(note))
    while len(current) < verse:
        current.append(None)
    current[verse - 1] = syllable
    while current and current[-1] is None:
        current.pop()
    note.verses = tuple(current)
    first = current[0] if current else None
    note.lyric = first.token if first else ""


def parse_verse(text: str) -> list[Syllable | None | str]:
    """
    The syllables of a verse in the ABC w: syntax, one item per note: a Syllable, None (no syllable), or "_" (the
    previous syllable is held over this note). The places in the words are set (normalize).
    """
    items: list[Syllable | None | str] = []
    hyphens: list[bool] = []                     # a hyphen follows the syllable (same index as items)
    current = ""
    text = str(text or "")[:MAX_VERSE_CHARS]
    i = 0
    after_hyphen = False

    def flush(hyphen: bool) -> None:
        nonlocal current
        items.append(Syllable(current.replace("~", ELISION)))
        hyphens.append(hyphen)
        current = ""

    while i < len(text):
        char = text[i]
        if char == "\\" and i + 1 < len(text) and text[i + 1] == "-":
            current += "-"
            i += 2
            continue
        if char in " \t|\n":
            if current:
                flush(False)
            after_hyphen = False
        elif char == "-":
            if current:
                flush(True)
                after_hyphen = True
            elif after_hyphen:
                items.append(None)               # "--": a note without a syllable, the word goes on
                hyphens.append(True)
            else:
                after_hyphen = True
                if hyphens:
                    hyphens[-1] = True           # "word -next": the hyphen belongs to the previous syllable
        elif char == "_":
            if current:
                flush(False)
            items.append("_")
            hyphens.append(False)
            after_hyphen = False
        elif char == "*":
            if current:
                flush(False)
            items.append(None)
            hyphens.append(False)
            after_hyphen = False
        else:
            current += char
            after_hyphen = False
        i += 1
    if current:
        flush(False)
    # the places in the words, from the hyphens; an extender after a syllable marks it
    out: list[Syllable | None | str] = []
    continuing = False
    last_syllable = -1
    for index, (item, hyphen) in enumerate(zip(items, hyphens)):
        if isinstance(item, Syllable):
            if continuing:
                syllabic = "middle" if hyphen else "end"
            else:
                syllabic = "begin" if hyphen else "single"
            out.append(replace(item, syllabic=syllabic))
            last_syllable = index
            continuing = hyphen
        else:
            if item == "_" and last_syllable >= 0 and isinstance(out[last_syllable], Syllable):
                out[last_syllable] = replace(out[last_syllable], extend=True)
            out.append(item)
            if item is None and hyphen:
                continuing = True
    return out


def assign_verse(notes: list[Note], verse: int, text: str) -> int:
    """Puts the syllables of a verse text on the notes in order (rests are not notes). Returns the notes used."""
    used = 0
    for note, item in zip(notes, parse_verse(text)):
        used += 1
        set_syllable(note, verse, item if isinstance(item, Syllable) else None)
    return used


def normalize(syllables: list[Syllable | None]) -> list[Syllable | None]:
    """
    The places in the words of a verse read note by note: a syllable after one followed by a hyphen continues the
    word (middle or end), a syllable not followed by one ends it. Readers that only know "a hyphen follows" (MIDI
    lyric events, Note.lyric tokens) get begin / middle / end right this way.
    """
    out: list[Syllable | None] = []
    continuing = False
    for syllable in syllables:
        if syllable is None:
            out.append(None)
            continue
        hyphen = syllable.hyphen_after
        if continuing:
            syllabic = "middle" if hyphen else "end"
        else:
            syllabic = "begin" if hyphen else "single"
        out.append(replace(syllable, syllabic=syllabic))
        continuing = hyphen
    return out


def verse_text(syllables: list[Syllable | None]) -> str:
    """A verse read note by note, back to the w: syntax (one item per note)."""
    items: list[str] = []
    for syllable in syllables:
        if syllable is None:
            items.append("*")
            continue
        body = re.sub(r"\s", "~", syllable.text.replace("-", "\\-")).replace(ELISION, "~")    # a line break too
        body = body.replace("*", "").replace("_", "").replace("|", "") or "~"
        items.append(body + ("-" if syllable.hyphen_after else ""))
    # an extender line continues over the notes without a syllable after an extended one
    out: list[str] = []
    holding = hyphen = False
    for syllable, item in zip(syllables, items):
        if syllable is None and holding:
            out.append(" _")
            continue
        holding = bool(syllable and syllable.extend)
        # no space after the hyphen of a split word; replace("- ", "-") on the joined text also ate the space
        # after an escaped "\-" ending a syllable (review 2026-10-29)
        out.append(("" if not out or hyphen else " ") + item)
        hyphen = bool(syllable and syllable.hyphen_after)
    return "".join(out)


def verses_of_part(part: Part, voice: int | None = None) -> list[list[tuple[Note, Syllable | None]]]:
    """For each verse, the (note, syllable) of the part's notes in order (one voice, or the notes with lyrics)."""
    notes = [n for n in sorted(part.notes, key=lambda n: (n.start, n.voice)) if voice is None or n.voice == voice]
    count = verse_count(notes)
    out = []
    for number in range(count):
        out.append([(n, (syllables_of(n) + (None,) * MAX_VERSES)[number]) for n in notes])
    return out


def verse_words(pairs: list[tuple[Note, Syllable | None]]) -> str:
    """The words of a verse as text (syllables joined, hyphens removed)."""
    words: list[str] = []
    current = ""
    for _, syllable in pairs:
        if syllable is None:
            continue
        text = syllable.text.replace(ELISION, " ")
        current += text
        if not syllable.hyphen_after:
            words.append(current)
            current = ""
    if current:
        words.append(current)
    return " ".join(words)


def lyric_voices(part: Part) -> list[int]:
    """The voices of the part whose notes carry lyrics (the first verse's voice first)."""
    return sorted({n.voice for n in part.notes if syllables_of(n)})
