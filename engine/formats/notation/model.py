"""
The neutral score model every notation reader produces and every writer consumes.

Time is counted in quarter-note beats as exact fractions (fractions.Fraction), from the start of the WRITTEN score:
repeats are not unrolled in the model. A Score has
  - measures: shared by all parts (number, start, length, time signature, key, tempo marks inside the measure,
    repeat signs and volta endings);
  - parts: name, General MIDI program, drums or not, and their notes. A Note is one onset: one or more MIDI pitches
    (a chord), a duration, a voice, the pitches tied to the next note, its lyrics. Rests are not stored: they are
    the gaps between notes, and writers fill them. A fretted part (guitar, bass: engine/formats/musician_files) also has its
    tuning and capo, and its notes the string and fret of each pitch: MusicXML then gets a TAB staff.
  - lyrics: Note.verses holds one Syllable (or None) per verse: its text, its place in the word (single, begin,
    middle, end: the hyphens between syllables), an extender line after it (a melisma: the syllable is held over the
    next notes, which have no syllable in that verse); an elision (two syllables under one note) is joined by the
    undertie character. Note.lyric is the first verse as one token ("Hel-" = followed by a hyphen), what the MIDI
    lyric events and the older code read; a note with only Note.lyric has that one verse (engine/formats/notation/lyrics.py).
  - vocal and keyboard layout: a part may name its clef (treble, treble_8 for a tenor, bass, alto...), have two
    staves (a piano: each note says its staff, 0 = chosen by pitch) and chord symbols (Part.chords); Score.groups
    are the brackets and braces joining staves (a choir, a piano reduction).

Readers fill a ScoreBuilder with notes positioned as (measure index, offset in the measure): finish() computes the
real measure lengths (the longest content any part puts in the measure; the time signature's length when a measure
is empty) and the absolute starts. play_order() unrolls repeats and endings for listening; performed() gives
the notes in playing order with ties merged.
"""

from __future__ import annotations

import bisect
import math
import re
from collections import Counter
from dataclasses import dataclass, field
from fractions import Fraction

MAX_NUMBER_TEXT = 64                        # characters of a number read from a file
XML_FORBIDDEN = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]")   # characters XML 1.0 does not allow
MAX_MEASURES = 20000
MAX_PARTS = 1000                            # parts (voices, staves) of one score: a full orchestra is about 60
MAX_MEASURE_BEATS = 4096                    # quarter notes a measure's content may reach (a hostile duration: 1e300)
MAX_NOTES = 200_000
MAX_PLAYED_MEASURES = 100_000
MAX_PLAYED_NOTES = 2_000_000                # notes of all the parts with the repeats unrolled
DEFAULT_BPM = 120.0


class NotationError(ValueError):
    """A score file that cannot be read (or a score that cannot be written); the text says why."""


def parse_int(text, default: int = 0) -> int:
    """An integer of untrusted text ("3", "3.0", " 7 "); default when it is not a finite number ("inf", "nan")."""
    try:
        value = float(str(text).strip())
    except (TypeError, ValueError):
        return default
    return int(value) if math.isfinite(value) else default


def parse_fraction(text) -> Fraction | None:
    """
    An exact number of untrusted text ("3/4", "0.75", "2"); None when it is not one. Exponent notation goes through
    float (rounded to a denominator of at most 10000): Fraction("1e999999999") would build a billion-digit integer.
    """
    if text is None:
        return None
    text = str(text).strip()
    if not text or len(text) > MAX_NUMBER_TEXT:
        return None
    try:
        if any(letter in text.lower() for letter in "ein"):        # exponent, inf, nan
            value = float(text)
            return Fraction(value).limit_denominator(10000) if math.isfinite(value) else None
        return Fraction(text)
    except (ValueError, ZeroDivisionError, OverflowError):
        return None


ELISION = "\u203f"                          # the undertie joining two syllables sung on one note
SYLLABIC = ("single", "begin", "middle", "end")


@dataclass(frozen=True)
class Syllable:
    text: str
    syllabic: str = "single"                         # single | begin | middle | end (hyphens before / after)
    extend: bool = False                             # an extender line follows: the syllable is held (melisma)

    @property
    def hyphen_after(self) -> bool:
        return self.syllabic in ("begin", "middle")

    @property
    def token(self) -> str:
        """The syllable as one token: "Hel-" when a hyphen follows (the form of Note.lyric)."""
        return self.text + ("-" if self.hyphen_after else "")


@dataclass
class ChordSymbol:
    start: Fraction                                  # quarter-note beats from the start of the written score
    text: str                                        # "Am7", "C/E", "N.C."


@dataclass
class StaffGroup:
    first: int                                       # index of the first and the last part joined
    last: int
    symbol: str = "bracket"                          # bracket (a choir, a section) | brace (a piano) | line | none
    name: str = ""
    barline: bool = True                             # bar lines drawn through the staves of the group


@dataclass
class Note:
    start: Fraction                     # quarter-note beats from the start of the written score
    duration: Fraction
    pitches: tuple[int, ...]            # MIDI numbers, lowest first
    voice: int = 1
    ties: tuple[int, ...] = ()          # pitches tied to the next note of the same pitch
    lyric: str = ""
    velocity: int = 80
    frets: tuple[tuple[int, int, int], ...] = ()    # (pitch, string, fret) on a fretted part: string 1 = the highest
    verses: tuple[Syllable | None, ...] = ()         # the syllable of each verse (index 0 = verse 1)
    staff: int = 0                                   # staff of a two-staff part (1 upper, 2 lower; 0 = by pitch)

    @property
    def end(self) -> Fraction:
        return self.start + self.duration


@dataclass
class Measure:
    number: str
    start: Fraction = Fraction(0)
    length: Fraction = Fraction(4)
    time: tuple[int, int] = (4, 4)
    key: tuple[int, bool] | None = None                 # (fifths: -7..7, minor); None = no key signature given
    tempos: list[tuple[Fraction, float]] = field(default_factory=list)   # (offset in the measure, quarter bpm)
    repeat_start: bool = False
    repeat_end: int = 0                                 # times the section is played (0 = no repeat sign here)
    endings: tuple[int, ...] = ()                       # volta numbers this measure belongs to

    @property
    def nominal(self) -> Fraction:
        return Fraction(self.time[0] * 4, self.time[1])


@dataclass
class Part:
    name: str
    program: int = 0
    drums: bool = False
    notes: list[Note] = field(default_factory=list)
    instrument: str = ""                                # the instrument name the file gives, when any
    tuning: tuple[int, ...] = ()                        # fretted part (tablature): open strings, lowest first
    capo: int = 0                                       # capo fret of a fretted part (frets count from the capo)
    clef: str = ""                                      # treble | treble_8 | bass | alto | tenor | percussion; "" = by range
    staves: int = 1                                     # 2 = a grand staff (piano): Note.staff says where each note goes
    chords: list[ChordSymbol] = field(default_factory=list)     # chord symbols written over the part
    voice_names: dict[int, str] = field(default_factory=dict)   # voices sharing the staff: {2: "Alto"} (a choir)


@dataclass
class Score:
    title: str = ""
    composer: str = ""
    source_format: str = ""                             # MusicXML, ABC, MuseScore, MIDI, JSON
    parts: list[Part] = field(default_factory=list)
    measures: list[Measure] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    groups: list[StaffGroup] = field(default_factory=list)     # brackets / braces over parts

    @property
    def end(self) -> Fraction:
        if self.measures:
            last = self.measures[-1]
            return last.start + last.length
        return max((n.end for p in self.parts for n in p.notes), default=Fraction(0))

    @property
    def note_count(self) -> int:
        return sum(len(p.notes) for p in self.parts)

    def measure_at(self, beat: Fraction) -> int:
        """Index of the measure containing `beat` (the last one for beats past the end)."""
        starts = [m.start for m in self.measures]
        return max(0, bisect.bisect_right(starts, beat) - 1)

    @property
    def has_repeats(self) -> bool:
        return any(m.repeat_end or m.endings for m in self.measures)


# ---------------------------------------------------------------------------
# Building a score from (measure, offset) positions
# ---------------------------------------------------------------------------

@dataclass
class _Pending:
    part: int
    measure: int
    offset: Fraction
    note: Note


class ScoreBuilder:
    """Collects measures and notes as the readers meet them; finish() lays them out in time."""

    def __init__(self, source_format: str, max_notes: int = MAX_NOTES):
        self.score = Score(source_format=source_format)
        self.max_notes = max_notes
        self._pending: list[_Pending] = []
        self._reached: dict[int, Fraction] = {}
        self._chords: list[tuple[int, int, Fraction, str]] = []

    def measure(self, index: int) -> Measure:
        """The measure `index` (created with the previous one's time signature and key when new)."""
        if index >= MAX_MEASURES:
            raise NotationError(f"too many measures (limit {MAX_MEASURES:,})")
        measures = self.score.measures
        while len(measures) <= index:
            previous = measures[-1] if measures else None
            measures.append(Measure(str(len(measures) + 1), time=previous.time if previous else (4, 4),
                                    key=previous.key if previous else None))
        return measures[index]

    def add_part(self, part: Part) -> int:
        if len(self.score.parts) >= MAX_PARTS:
            raise NotationError(f"too many parts (limit {MAX_PARTS:,})")
        self.score.parts.append(part)
        return len(self.score.parts) - 1

    def reach(self, measure: int, offset: Fraction) -> None:
        """Content of some part reaches `offset` in the measure (notes and rests)."""
        self.measure(measure)
        if offset > MAX_MEASURE_BEATS:
            raise NotationError(f"measure {measure + 1} would last {float(offset):.3g} quarter notes "
                                f"(limit {MAX_MEASURE_BEATS:,}): a damaged duration")
        if offset > self._reached.get(measure, Fraction(0)):
            self._reached[measure] = offset

    def note(self, part: int, measure: int, offset: Fraction, note: Note) -> None:
        if len(self._pending) >= self.max_notes:
            raise NotationError(f"too many notes (limit {self.max_notes:,})")
        if note.duration <= 0 or not note.pitches:
            return
        self.reach(measure, offset + note.duration)
        self._pending.append(_Pending(part, measure, offset, note))

    def chord_symbol(self, part: int, measure: int, offset: Fraction, text: str) -> None:
        """A chord symbol over the part at (measure, offset)."""
        text = str(text).strip()[:40]
        if text and len(self._chords) < self.max_notes:
            self.measure(measure)
            self._chords.append((part, measure, offset, text))

    def finish(self) -> Score:
        measures = self.score.measures
        while len(measures) > 1 and (len(measures) - 1) not in self._reached:
            measures.pop()                  # a bar line at the very end opens a measure nobody fills
        start = Fraction(0)
        for index, measure in enumerate(self.score.measures):
            reached = self._reached.get(index, Fraction(0))
            measure.length = reached if reached > 0 else measure.nominal
            measure.start = start
            start += measure.length
        for item in self._pending:
            measure = self.score.measures[item.measure]
            item.note.start = measure.start + item.offset
            self.score.parts[item.part].notes.append(item.note)
        for part_index, measure_index, offset, text in self._chords:
            if measure_index < len(self.score.measures):
                start = self.score.measures[measure_index].start + offset
                self.score.parts[part_index].chords.append(ChordSymbol(start, text))
        for part in self.score.parts:
            part.notes.sort(key=lambda n: (n.start, n.voice, n.pitches))
            part.chords.sort(key=lambda c: c.start)
        return self.score


def measures_from_bars(end: Fraction, bars: list[Fraction], signatures: list[tuple[Fraction, tuple[int, int]]],
                       keys: list[tuple[Fraction, tuple[int, bool]]] = (),
                       tempos: list[tuple[Fraction, float]] = ()) -> list[Measure]:
    """
    Measures from absolute bar-line positions (readers of formats that write bar lines between the notes: Humdrum,
    Capella, NoteWorthy): a measure from each bar line to the next, the last one up to `end`. A stretch longer than
    its time signature without a bar line is cut every nominal measure (a missing bar line at a line break).
    Time signatures, keys and tempos apply from their positions.
    """
    signatures = sorted(signatures) or [(Fraction(0), (4, 4))]
    edges = sorted({b for b in bars if 0 < b < end} | {Fraction(0)})
    edges.append(max(end, edges[-1]))
    measures: list[Measure] = []
    for low, high in zip(edges, edges[1:] or [edges[0]]):
        time = next((t for b, t in reversed(signatures) if b <= low), signatures[0][1])
        nominal = Fraction(time[0] * 4, time[1])
        position = low
        while True:
            length = high - position
            if length > nominal and len(measures) < MAX_MEASURES:
                length = nominal
            measures.append(Measure(str(len(measures) + 1), position, length if length > 0 else nominal, time))
            position += length
            if position >= high or length <= 0 or len(measures) >= MAX_MEASURES:
                break
        if len(measures) >= MAX_MEASURES:
            raise NotationError(f"too many measures (limit {MAX_MEASURES:,})")
    starts = [m.start for m in measures]
    current = None
    ordered_keys = sorted(keys)
    for measure in measures:
        found = [k for b, k in ordered_keys if b <= measure.start]
        current = found[-1] if found else current
        measure.key = current
    for at, bpm in tempos:
        target = measures[max(0, bisect.bisect_right(starts, at) - 1)]
        offset = at - target.start
        target.tempos = [t for t in target.tempos if t[0] != offset] + [(offset, bpm)]
    return measures


def measures_by_end(measures: list[Measure]) -> dict[Fraction, Measure]:
    """{end position: the first measure ending there}: where a repeat sign read at a bar-line position belongs."""
    ends: dict[Fraction, Measure] = {}
    for measure in measures:
        ends.setdefault(measure.start + measure.length, measure)
    return ends


# ---------------------------------------------------------------------------
# Playing order: repeats and endings unrolled
# ---------------------------------------------------------------------------

def play_order(measures: list[Measure]) -> list[int]:
    """
    Measure indexes in playing order. A backward repeat sign jumps to the last forward repeat sign (or the start, or
    the measure after the previous backward repeat) until the section has been played `repeat_end` times; a measure
    of a volta ending is played only on the passes its numbers name.
    """
    order: list[int] = []
    index, section, passage = 0, 0, 1
    while index < len(measures) and len(order) < MAX_PLAYED_MEASURES:
        measure = measures[index]
        if measure.repeat_start and index != section:
            section, passage = index, 1
        if measure.endings and passage not in measure.endings:
            index += 1
            continue
        order.append(index)
        if measure.repeat_end:
            if passage < max(2, measure.repeat_end) and len(order) < MAX_PLAYED_MEASURES:
                passage += 1
                index = section
                continue
            section, passage = index + 1, 1
        index += 1
    return order


@dataclass
class PlayedNote:
    pitch: int
    start: Fraction
    duration: Fraction
    velocity: int
    lyric: str = ""


def performed(score: Score, expand_repeats: bool = True) -> tuple[list[list[PlayedNote]], list[tuple[Fraction, Measure]]]:
    """
    (notes of every part in playing order with ties merged, [(played start, measure)]). Without expand_repeats the
    written order is kept.
    """
    measures = score.measures
    order = play_order(measures) if expand_repeats else list(range(len(measures)))
    played: list[tuple[Fraction, Measure]] = []
    position = Fraction(0)
    for index in order:
        played.append((position, measures[index]))
        position += measures[index].length
    starts = [m.start for m in measures]
    # The total is counted before anything is built: a crowded measure repeated 100,000 times is refused at once,
    # not after millions of notes were unrolled (same limit and message as the check while unrolling below)
    if measures:
        plays = Counter(order)
        total = 0
        for part in score.parts:
            for note in part.notes:
                total += plays.get(max(0, bisect.bisect_right(starts, note.start) - 1), 0) * len(note.pitches)
        if total > MAX_PLAYED_NOTES:
            raise NotationError(f"the score played with its repeats has more than {MAX_PLAYED_NOTES:,} notes")
    parts_out: list[list[PlayedNote]] = []
    budget = MAX_PLAYED_NOTES               # a repeat of a crowded measure played 100,000 times would never fit
    for part in score.parts:
        by_measure: dict[int, list[Note]] = {}
        for note in part.notes:
            by_measure.setdefault(max(0, bisect.bisect_right(starts, note.start) - 1), []).append(note)
        if not measures:
            by_measure = {0: list(part.notes)}
            played_here = [(Fraction(0), Measure("1", Fraction(0)))]
            order_here = [0]
        else:
            played_here, order_here = played, order
        raw: list[tuple[int, Fraction, Fraction, int, bool, str]] = []
        for (where, measure), index in zip(played_here, order_here):
            budget -= sum(len(note.pitches) for note in by_measure.get(index, ()))
            if budget < 0:
                raise NotationError(f"the score played with its repeats has more than {MAX_PLAYED_NOTES:,} notes")
            for note in by_measure.get(index, ()):
                shift = where - measure.start
                for number, pitch in enumerate(note.pitches):
                    raw.append((pitch, note.start + shift, note.duration, note.velocity, pitch in note.ties,
                                note.lyric if number == 0 else ""))
        raw.sort(key=lambda item: (item[1], item[0]))
        merged: list[PlayedNote] = []
        open_ties: dict[int, tuple[PlayedNote, Fraction]] = {}
        for pitch, start, duration, velocity, tied, lyric in raw:
            waiting = open_ties.pop(pitch, None)
            if waiting is not None and waiting[1] == start:
                waiting[0].duration += duration
                note = waiting[0]
            else:
                note = PlayedNote(pitch, start, duration, velocity, lyric)
                merged.append(note)
            if tied:
                open_ties[pitch] = (note, start + duration)
        merged.sort(key=lambda n: (n.start, n.pitch))
        parts_out.append(merged)
    return parts_out, played


# ---------------------------------------------------------------------------
# Durations and pitch spelling shared by the writers
# ---------------------------------------------------------------------------

NOTE_TYPES = (("breve", Fraction(8)), ("whole", Fraction(4)), ("half", Fraction(2)), ("quarter", Fraction(1)),
              ("eighth", Fraction(1, 2)), ("16th", Fraction(1, 4)), ("32nd", Fraction(1, 8)), ("64th", Fraction(1, 16)),
              ("128th", Fraction(1, 32)))
TYPE_BEATS = dict(NOTE_TYPES)


def notation_of(duration: Fraction) -> tuple[str, int, tuple[int, int] | None] | None:
    """(type, dots, tuplet (actual, normal) or None) for a duration one notehead can show, else None."""
    for ratio in (None, (3, 2), (5, 4), (6, 4), (7, 4)):
        scaled = duration if ratio is None else duration * Fraction(ratio[0], ratio[1])
        for name, beats in NOTE_TYPES:
            for dots, factor in ((0, Fraction(1)), (1, Fraction(3, 2)), (2, Fraction(7, 4))):
                if scaled == beats * factor:
                    return name, dots, ratio
    return None


def split_duration(duration: Fraction) -> list[Fraction]:
    """A duration as tied pieces each of which one notehead can show (largest first)."""
    if notation_of(duration) is not None:
        return [duration]
    pieces: list[Fraction] = []
    left = duration
    for _, beats in NOTE_TYPES:
        while left >= beats and len(pieces) < 16:
            pieces.append(beats)
            left -= beats
    if left > 0:
        if notation_of(left) is not None or not pieces:
            pieces.append(left)
        else:
            pieces[-1] += left              # a remainder no notehead shows: kept exact on the last piece
    return pieces


SHARP_NAMES = (("C", 0), ("C", 1), ("D", 0), ("D", 1), ("E", 0), ("F", 0), ("F", 1), ("G", 0), ("G", 1), ("A", 0),
               ("A", 1), ("B", 0))
FLAT_NAMES = (("C", 0), ("D", -1), ("D", 0), ("E", -1), ("E", 0), ("F", 0), ("G", -1), ("G", 0), ("A", -1), ("A", 0),
              ("B", -1), ("B", 0))
STEP_SEMITONES = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}
SHARP_ORDER = "FCGDAEB"


def spell(pitch: int, fifths: int = 0) -> tuple[str, int, int]:
    """(step, alter, octave) of a MIDI pitch; flats in flat keys. Octave 4 starts at middle C (60)."""
    step, alter = (FLAT_NAMES if fifths < 0 else SHARP_NAMES)[pitch % 12]
    octave = pitch // 12 - 1
    return step, alter, octave


def midi_pitch(step: str, alter: int, octave: int) -> int:
    return (octave + 1) * 12 + STEP_SEMITONES[step.upper()] + alter


def key_alterations(fifths: int) -> dict[str, int]:
    """The alteration of each step in a key signature of `fifths` sharps (negative = flats)."""
    alters = {step: 0 for step in "CDEFGAB"}
    if fifths > 0:
        for step in SHARP_ORDER[:min(7, fifths)]:
            alters[step] = 1
    elif fifths < 0:
        for step in reversed(SHARP_ORDER[-min(7, -fifths):]):
            alters[step] = -1
    return alters


def bpm_text(value: float) -> str:
    return f"{value:g}" if value == int(value) else f"{value:.2f}".rstrip("0").rstrip(".")


def beats_text(value: Fraction) -> str:
    return str(value.numerator) if value.denominator == 1 else f"{float(value):g}"
