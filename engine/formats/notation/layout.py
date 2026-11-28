"""
From a part's notes to what a notation writer prints: voices, measures, rests and ties.

voices(): the notes of a part as voices that never overlap: a note goes to its own voice number when that voice is
free at its start, otherwise to the first free voice (at most MAX_VOICES; beyond that the earlier note is shortened,
or the pitches join its chord when both start together).

measure_events(): for every measure, the events of each voice in order: notes and the rests between them, notes
crossing a bar line split into tied pieces. Voice 1 always fills its measure (a whole-measure rest when empty); the
other voices only appear in measures where they play. Each note's first piece carries its syllables (every verse).

staff_parts(): a two-staff part (a piano) as one part per staff, its notes on the staff they name (or by pitch:
middle C and above on the upper staff), so that each staff is laid out on its own.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from fractions import Fraction

from engine.formats.notation.lyrics import syllables_of
from engine.formats.notation.model import Note, Part, Score, Syllable

MAX_VOICES = 4


@dataclass
class Event:
    offset: Fraction                        # in the measure
    duration: Fraction
    pitches: tuple[int, ...]                # () = a rest
    tie_start: tuple[int, ...] = ()         # pitches tied to the next event of the voice
    tie_stop: tuple[int, ...] = ()          # pitches tied from the previous event
    lyric: str = ""
    whole_measure: bool = False             # a rest filling an empty measure
    frets: tuple[tuple[int, int, int], ...] = ()    # (pitch, string, fret) of a fretted part's note
    verses: tuple[Syllable | None, ...] = ()        # the syllables of the note (first piece only)


@dataclass
class VoiceLine:
    number: int
    notes: list[Note] = field(default_factory=list)


def voices(part: Part) -> list[VoiceLine]:
    lines: dict[int, VoiceLine] = {}
    for original in sorted(part.notes, key=lambda n: (n.start, n.voice, -n.duration)):
        note = replace(original)                    # the score's own notes are never changed
        wanted = note.voice if 1 <= note.voice <= MAX_VOICES else 1
        order = [wanted] + [v for v in range(1, MAX_VOICES + 1) if v != wanted]
        chosen = next((v for v in order if v not in lines or lines[v].notes[-1].end <= note.start), None)
        if chosen is None:
            # every voice busy: the voice whose note ends first gives way
            line = min(lines.values(), key=lambda item: item.notes[-1].end)
            last = line.notes[-1]
            if last.start == note.start:
                last.pitches = tuple(sorted(set(last.pitches) | set(note.pitches)))
                continue
            line.notes[-1] = Note(last.start, note.start - last.start, last.pitches, last.voice, (), last.lyric,
                                  last.velocity, verses=last.verses)
            chosen = line.number
        line = lines.setdefault(chosen, VoiceLine(chosen))
        line.notes.append(note)
    return [lines[number] for number in sorted(lines)]


def measure_events(score: Score, part: Part) -> list[dict[int, list[Event]]]:
    """[measure index] -> {voice number: events}."""
    measures = score.measures
    out: list[dict[int, list[Event]]] = [{} for _ in measures]
    if not measures:
        return out
    starts = [m.start for m in measures]
    import bisect

    for line in voices(part):
        pieces: dict[int, list[Event]] = {}
        previous_ties: tuple[int, ...] = ()
        previous_end: Fraction | None = None
        for note in line.notes:
            if previous_end is not None and note.start != previous_end:
                previous_ties = ()
            position, left = note.start, note.duration
            first = True
            while left > 0:
                index = max(0, bisect.bisect_right(starts, position) - 1)
                measure = measures[index]
                room = measure.start + measure.length - position
                length = left if room <= 0 or index == len(measures) - 1 else min(left, room)
                last_piece = length >= left
                stop = tuple(p for p in note.pitches if p in previous_ties) if first else note.pitches
                start_ties = tuple(p for p in note.pitches if p in note.ties) if last_piece else note.pitches
                pieces.setdefault(index, []).append(Event(position - measure.start, length, note.pitches, start_ties,
                                                          stop, note.lyric if first else "", frets=note.frets,
                                                          verses=syllables_of(note) if first else ()))
                position += length
                left -= length
                first = False
            previous_ties = tuple(p for p in note.pitches if p in note.ties)
            previous_end = note.end
        for index, events in pieces.items():
            out[index][line.number] = _with_rests(events, measures[index].length)
    for index, measure in enumerate(measures):
        if 1 not in out[index]:
            out[index][1] = [Event(Fraction(0), measure.length, (), whole_measure=True)]
        out[index] = dict(sorted(out[index].items()))
    return out


def _with_rests(events: list[Event], length: Fraction) -> list[Event]:
    filled: list[Event] = []
    position = Fraction(0)
    for event in sorted(events, key=lambda e: e.offset):
        if event.offset > position:
            filled.append(Event(position, event.offset - position, ()))
        if event.offset < position:                       # cannot happen in a voice; kept safe
            continue
        filled.append(event)
        position = event.offset + event.duration
    if position < length:
        filled.append(Event(position, length - position, ()))
    return filled


def event_syllables(event: Event) -> tuple[Syllable | None, ...]:
    """The syllables of an event (its verses, or the one verse of its lyric token)."""
    if event.verses:
        return event.verses
    if event.lyric:
        token = event.lyric
        return (Syllable(token[:-1], "begin") if token.endswith("-") and len(token) > 1 else Syllable(token),)
    return ()


SPLIT_PITCH = 60                            # middle C: the upper staff of a grand staff when the note names none


def staff_of(note: Note) -> int:
    if note.staff in (1, 2):
        return note.staff
    return 1 if (sum(note.pitches) / len(note.pitches) if note.pitches else SPLIT_PITCH) >= SPLIT_PITCH else 2


def staff_parts(part: Part) -> list[Part]:
    """The part per staff: one part for a single staff, two (upper, lower) for a two-staff part."""
    if part.staves < 2 or part.drums or part.tuning:
        return [part]
    out = []
    for staff in (1, 2):
        out.append(replace(part, notes=[n for n in part.notes if staff_of(n) == staff], staves=1,
                           clef=("treble" if staff == 1 else "bass"), chords=part.chords if staff == 1 else []))
    return out


# Clefs: name -> (MusicXML sign, line, octave change)
CLEFS = {"treble": ("G", 2, 0), "treble_8": ("G", 2, -1), "bass": ("F", 4, 0), "alto": ("C", 3, 0),
         "tenor": ("C", 4, 0), "soprano": ("C", 1, 0), "baritone": ("F", 3, 0), "treble^8": ("G", 2, 1),
         "bass_8": ("F", 4, -1), "percussion": ("percussion", 2, 0)}


def clef_name(part: Part) -> str:
    """The clef of a part: the one it names, else percussion for drums, bass for a low range, treble otherwise."""
    if part.clef in CLEFS:
        return part.clef
    if part.drums:
        return "percussion"
    pitches = [p for n in part.notes for p in n.pitches]
    average = sum(pitches) / len(pitches) if pitches else 60
    return "bass" if average < 57 else "treble"


def clef_from(sign: str, line: int, octave: int = 0) -> str:
    """The clef name of a (sign, line, octave change); "" when it is not one of CLEFS."""
    sign = "percussion" if sign.lower() == "percussion" else sign.upper()
    for name, spec in CLEFS.items():
        if spec == (sign, line, octave):
            return name
    return {"G": "treble", "F": "bass", "percussion": "percussion"}.get(sign, "")
