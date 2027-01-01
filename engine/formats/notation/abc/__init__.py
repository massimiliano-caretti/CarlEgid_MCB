"""
ABC notation (abcnotation.com, standard 2.1): reading every tune of a file and writing one.

A file holds one or more tunes, each starting with an X: line; the header fields (T: title, C: composer, M: meter,
L: unit note length, Q: tempo, V: voices, K: key, the last header field) come first, then the music. Reading the
music:
  notes        accidental (^ ^^ _ __ =), letter (C = middle C, c an octave higher), octave marks (' up, , down) and a
               length multiplying the unit (2, /, //, 3/2, /4...); accidentals last until the bar line, the key
               signature applies otherwise (K: with modes: dor, mix, phr, lyd, loc, m / min, and explicit accidentals)
  rests        z / x (invisible), Z / X multi-measure rests (Z4)
  chords       [CEG]2 (the outer length multiplies the first note's)
  rhythm       ties (-), broken rhythm (> < >> <<), tuplets ((3, (p:q:r)
  bars         | || |] [| and repeats |: :| :: with volta endings ([1 |1 :|2 [1,3)
  voices       V: (one part per voice, name="..."), overlay & (a second voice inside the bar)
  fields       inline [K:] [M:] [L:] [Q:] [V:], body field lines, w: lyrics aligned syllable by syllable (- splits,
               _ holds the syllable over the note (an extender), * skips a note, ~ joins words on one note: an
               elision); consecutive w: lines under the same music are the verses 1, 2, 3...
  chords       "Am" before a note is a chord symbol (a quoted text starting with ^ _ < > @ is an annotation: ignored)
  layout       V: clef= (treble, treble-8, bass, alto, tenor, perc), %%score with [ ] brackets and { } braces
               joining staves (a choir, a piano)
  MIDI         %%MIDI program n, %%MIDI channel 10 (drums)
Ignored: annotations, decorations (!trill!, ~ . H...), grace notes {..}, slurs.

Writing: the header, one V: per voice of every part (with %%MIDI program / channel 10), the key with its mode,
inline changes of meter, key and tempo, notes spelled against the key signature and the accidentals already in the
bar, lengths in L:1/8 units, tuplets as (p:q:r, ties, repeat bar lines and endings, chord symbols in quotes,
four measures per line, under each line one w: line per verse that has lyrics there; a %%score line with the
brackets / braces of the score's groups (each staff's voices in parentheses); a two-staff part (a piano) as one
voice set per staff (the lower one Pn_lower, bass clef).
"""
# ruff: noqa: F401

from __future__ import annotations

# Split by responsibility into: common, read, write. Every name of the old module stays importable from here: its
# imports, then its definitions (re-exports).
import re
from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path

from engine.formats.notation.layout import Event, clef_name, measure_events, staff_parts, voices
from engine.formats.notation.lyrics import parse_verse, set_syllable, verse_text
from engine.formats.notation.model import (
    Measure, NotationError, Note, Part, Score, ScoreBuilder, StaffGroup, Syllable, bpm_text, key_alterations,
    midi_pitch, notation_of, spell, split_duration,
)
from engine.formats.common.budget import check_size

from engine.formats.notation.abc.common import (
    ABC_CLEFS,
    BAR,
    CLEF_NAMES,
    DECORATION_CHARS,
    ENDING,
    FIELD_LINE,
    INLINE_FIELD,
    MAJOR_FIFTHS,
    MAJOR_NAMES,
    MAX_FILE_BYTES,
    MAX_SLASHES,
    MAX_TUNES,
    MINOR_NAMES,
    MODES,
    MULTI_REST,
    NOTE,
    REST,
    TUPLET,
    _Voice,
    _legacy_syllable,
    _length,
    parse_key,
    parse_meter,
    parse_tempo,
    parse_unit,
)
from engine.formats.notation.abc.read import (
    _TuneReader,
    parse_abc,
    read_abc,
    split_tunes,
)
from engine.formats.notation.abc.write import (
    UNIT,
    _length_text,
    _note_text,
    _one_line,
    _score_directive,
    _voice_lines,
    key_text,
    write_abc,
)
