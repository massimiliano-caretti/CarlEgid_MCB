"""
Transposition of whole files by a number of semitones (the shift itself comes from harmony.fit_transposition or the
user): every pitched note moves, drums never; key signatures move to the key with the fewest accidentals (Db major,
not C# major) so the spelling of the written result is the usual one; chord symbols move with chords.transpose_chord.

  MIDI   note-on / note-off / polyphonic aftertouch of every channel but 10, key-signature meta events
  score  engine/formats/notation Score: notes of non-drum parts (tablature frets are dropped: they no longer match), chord
         symbols, measure keys; written back as MusicXML by the existing writer (create_score can then engrave it)
"""

from __future__ import annotations

import copy

from engine.formats.midi import smf
from engine.formats.midi.theory import DRUM_CHANNEL, MAJOR_KEYS, MINOR_KEYS
from engine.domains.arts.music import MusicError
from engine.formats.musician_files.chords import key_spelling, transpose_chord


def moved_key(fifths: int, minor: bool, semitones: int) -> int:
    tonic = ((7 * fifths) + (9 if minor else 0)) % 12
    name, _flats = key_spelling(tonic + semitones, minor)
    return (MINOR_KEYS if minor else MAJOR_KEYS)[name]


def _check(semitones: int) -> int:
    semitones = int(semitones)
    if not -36 <= semitones <= 36:
        raise MusicError("semitones must be within -36..36")
    return semitones


def transpose_midi(midi: smf.MidiFile, semitones: int) -> tuple[smf.MidiFile, int]:
    """(a transposed copy, notes moved); MusicError when a note would leave 0..127."""
    semitones = _check(semitones)
    result = copy.deepcopy(midi)
    moved = 0
    for track in result.tracks:
        events = []
        for event in track.events:
            if event.type in ("note_on", "note_off", "poly_aftertouch") and event.channel != DRUM_CHANNEL:
                pitch = event.data[0] + semitones
                if not 0 <= pitch <= 127:
                    raise MusicError(f"a note would leave the MIDI range ({event.data[0]} + {semitones})")
                event = copy.copy(event)
                event.data = (pitch, *event.data[1:])
                moved += event.type == "note_on"
            elif event.type == "meta" and (key := smf.key_signature_of(event)) is not None:
                event = smf.meta_key_signature(event.tick, moved_key(key[0], key[1], semitones), key[1])
            events.append(event)
        track.events = events
    return result, moved


def transpose_score(score, semitones: int):
    """A transposed copy of an engine/formats/notation Score."""
    semitones = _check(semitones)
    result = copy.deepcopy(score)
    for part in result.parts:
        if part.drums:
            continue
        for note in part.notes:
            pitches = tuple(p + semitones for p in note.pitches)
            if any(not 0 <= p <= 127 for p in pitches):
                raise MusicError("a note would leave the MIDI range")
            note.pitches = pitches
            note.ties = tuple(p + semitones for p in note.ties)
            note.frets = ()
        part.tuning = ()
        part.capo = 0
        for chord in part.chords:
            chord.text = transpose_chord(chord.text, semitones)
    for measure in result.measures:
        if measure.key is not None:
            measure.key = (moved_key(measure.key[0], measure.key[1], semitones), measure.key[1])
    return result
