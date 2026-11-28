"""Writing a score as **kern: one column per staff, durations, pitches, decorations, lyrics."""

from __future__ import annotations

import bisect
from fractions import Fraction

from engine.formats.notation.layout import Event, clef_name, measure_events, staff_parts
from engine.formats.notation.model import (
    ELISION, Measure, NotationError, Part, Score, Syllable, bpm_text, spell,
    split_duration,
)

from engine.formats.notation.kern.read import FLATS, KERN_CLEFS, SHARPS


# ---------------------------------------------------------------------------
# Writing
# ---------------------------------------------------------------------------

def _recip(piece: Fraction) -> str:
    """The kern duration of a length: 4, 8., 12, 0 (a breve), or a rational 3%2."""
    for dots in (0, 1, 2):
        base = piece / (2 - Fraction(1, 2 ** dots))
        if base == 8:
            return "0" + "." * dots
        if base == 16:
            return "00" + "." * dots
        recip = Fraction(4) / base
        if recip.denominator == 1 and recip.numerator > 0:
            return f"{recip.numerator}" + "." * dots
    recip = Fraction(4) / piece
    return f"{recip.numerator}%{recip.denominator}"


def _kern_pitch(pitch: int, fifths: int) -> str:
    step, alter, octave = spell(pitch, fifths)
    letters = step.lower() * (octave - 3) if octave >= 4 else step.upper() * (4 - octave)
    return letters + ("#" * alter if alter > 0 else "-" * -alter)


def _key_token(fifths: int) -> str:
    if fifths >= 0:
        return "*k[" + "".join(f"{c}#" for c in SHARPS[:fifths]) + "]"
    return "*k[" + "".join(f"{c}-" for c in FLATS[:-fifths]) + "]"


def _one_line(text: str) -> str:
    """A token or record on one line: a tab would start another spine, a line break another record."""
    return " ".join(str(text).split())


def _text_token(syllable: Syllable) -> str:
    text = _one_line(syllable.text.replace(ELISION, " ")) or "_"
    if syllable.syllabic in ("middle", "end"):
        text = "-" + text
    if syllable.hyphen_after:
        text += "-"
    return text


class _Column:
    def __init__(self, kind: str):
        self.kind = kind
        self.tokens: dict[Fraction, str] = {}
        self.header: list[str] = []
        self.syllables: dict[Fraction, tuple] = {}


def write_kern(score: Score) -> str:
    if not score.measures:
        raise NotationError("the score has no measures")
    first = score.measures[0]
    columns: list[_Column] = []
    staff_number = 0
    staff_numbers: list[tuple[Part, Part, int, int]] = []
    first_staff: dict[int, int] = {}
    last_staff: dict[int, int] = {}
    for part_number, whole in enumerate(score.parts, 1):
        for part in staff_parts(whole):
            staff_number += 1
            staff_numbers.append((whole, part, staff_number, part_number))
            first_staff.setdefault(part_number - 1, staff_number)
            last_staff[part_number - 1] = staff_number
    for whole, part, number, part_number in reversed(staff_numbers):   # the lowest staff in the first spine
        events = measure_events(score, part)
        voices = sorted({v for measure in events for v in measure}) or [1]
        for voice in voices:
            column = _Column("**kern")
            name = whole.name if voice == 1 else whole.voice_names.get(voice, whole.name)
            column.header = [f"*part{part_number}", f"*staff{number}", f'*I"{_one_line(name)}',
                             f"*clef{KERN_CLEFS.get(clef_name(part), 'G2')}"]
            verses = _fill(score, events, voice, column)
            columns.append(column)
            for verse_number in range(verses):
                text = _Column("**text")
                text.header = [f"*part{part_number}", f"*staff{number}", "*", "*"]
                for at, syllables in column.syllables.items():
                    if len(syllables) > verse_number and syllables[verse_number] is not None:
                        text.tokens[at] = _text_token(syllables[verse_number])
                columns.append(text)
    lines = []
    if score.title:
        lines.append(f"!!!OTL: {_one_line(score.title)}")
    if score.composer:
        lines.append(f"!!!COM: {_one_line(score.composer)}")
    decoration = _decoration(score, first_staff, last_staff)
    if decoration:
        lines.append(f"!!!system-decoration: {decoration}")
    lines.append("\t".join(c.kind for c in columns))
    for row in range(4):
        lines.append("\t".join(c.header[row] if row < len(c.header) else "*" for c in columns))
    key = first.key or (0, False)
    lines.append("\t".join(_key_token(key[0]) if c.kind == "**kern" else "*" for c in columns))
    lines.append("\t".join(f"*M{first.time[0]}/{first.time[1]}" if c.kind == "**kern" else "*" for c in columns))
    if first.tempos and first.tempos[0][0] == 0:
        lines.append("\t".join(f"*MM{bpm_text(round(first.tempos[0][1], 2))}" if c.kind == "**kern" else "*"
                               for c in columns))
    previous: Measure | None = None
    all_times = sorted({at for c in columns for at in c.tokens})     # sliced per measure (not rescanned)
    for index, measure in enumerate(score.measures):
        if previous is not None:
            bar = f"={measure.number}" if str(measure.number).isdigit() else f"={index + 1}"
            if previous.repeat_end and measure.repeat_start:
                bar += ":|!|:"
            elif previous.repeat_end:
                bar += ":|!"
            elif measure.repeat_start:
                bar += "!|:"
            lines.append("\t".join(bar for _ in columns))
            if (previous.key or (0, False)) != (measure.key or (0, False)):
                lines.append("\t".join(_key_token((measure.key or (0, False))[0]) if c.kind == "**kern" else "*"
                                       for c in columns))
            if previous.time != measure.time:
                lines.append("\t".join(f"*M{measure.time[0]}/{measure.time[1]}" if c.kind == "**kern" else "*"
                                       for c in columns))
        elif measure.repeat_start:
            lines.append("\t".join("=1-!|:" for _ in columns))
        low = bisect.bisect_left(all_times, measure.start)
        high = bisect.bisect_left(all_times, measure.start + measure.length)
        for at in all_times[low:high]:
            lines.append("\t".join(c.tokens.get(at, ".") for c in columns))
        previous = measure
    last = score.measures[-1]
    lines.append("\t".join("=:|!" if last.repeat_end else "==" for _ in columns))
    lines.append("\t".join("*-" for _ in columns))
    return "\n".join(lines) + "\n"


def _decoration(score: Score, first_staff: dict[int, int], last_staff: dict[int, int]) -> str:
    """The staff groups as a system-decoration: [s1,s2] for a bracket, {s3,s4} for a brace (a two-staff part too)."""
    groups = sorted((g for g in score.groups if 0 <= g.first <= g.last < len(score.parts)),
                    key=lambda g: (g.first, -g.last))
    if not groups and all(p.staves < 2 for p in score.parts):
        return ""
    items: list[str] = []
    for index, part in enumerate(score.parts):
        opening = "".join("[" if g.symbol == "bracket" else "{" for g in groups if g.first == index
                          and not (g.first == g.last and part.staves >= 2))
        closing = "".join("]" if g.symbol == "bracket" else "}" for g in reversed(groups) if g.last == index
                          and not (g.first == g.last and part.staves >= 2))
        staves = ",".join(f"s{n}" for n in range(first_staff[index], last_staff[index] + 1))
        if part.staves >= 2:
            staves = "{" + staves + "}"
        items.append(opening + staves + closing)
    return ",".join(items).replace(",]", "]").replace(",}", "}")


def _fill(score: Score, events: list[dict[int, list[Event]]], voice: int, column: _Column) -> int:
    """The tokens of one voice column at their absolute times; returns its number of verses."""
    fifths = 0
    verses = 0
    for index, measure in enumerate(score.measures):
        if measure.key is not None:
            fifths = measure.key[0]
        voice_events = events[index].get(voice) or [Event(Fraction(0), measure.length, (), whole_measure=True)]
        for event in voice_events:
            position = measure.start + event.offset
            pieces = [event.duration] if event.whole_measure and _recip(event.duration).find("%") < 0 \
                else split_duration(event.duration)
            for number, piece in enumerate(pieces):
                first, last = number == 0, number == len(pieces) - 1
                duration = _recip(piece)
                if not event.pitches:
                    column.tokens[position] = duration + "r"
                else:
                    tokens = []
                    for pitch in event.pitches:
                        stop = pitch in event.tie_stop if first else True
                        start = pitch in event.tie_start if last else True
                        tie = "[" if start and not stop else ""
                        suffix = "_" if start and stop else "]" if stop else ""
                        tokens.append(f"{tie}{duration}{_kern_pitch(pitch, fifths)}{suffix}")
                    column.tokens[position] = " ".join(tokens)
                    if first and event.verses:
                        column.syllables[position] = event.verses
                        verses = max(verses, len(event.verses))
                position += piece
    return verses
