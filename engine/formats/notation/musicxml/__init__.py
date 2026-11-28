"""
MusicXML: reading (score-partwise and score-timewise, uncompressed .musicxml / .xml and compressed .mxl) and writing
(score-partwise 4.0).

Reading. The part list gives each part its name, instruments (score-instrument) and MIDI settings (midi-program 1-128,
midi-channel: 10 = drums, midi-unpitched for percussion). In each measure: <attributes> (divisions per quarter note,
key fifths / mode, time beats / beat-type, transpose: written pitches are moved to sounding pitch), <note> (pitch or
unpitched or rest, duration in divisions, chord, voice, ties, lyrics; grace and cue notes take no time and are left
out), <backup> / <forward> (moving the position for another voice or staff), <direction> / <sound> (tempo from
sound/@tempo or a metronome mark, with an optional offset), <barline> (repeat signs with times, volta endings). A
timewise file (measures containing parts) is read part by part the same way.
A compressed .mxl is a zip: META-INF/container.xml names the score (rootfile full-path); without it the first .xml /
.musicxml outside META-INF is read.

Untrusted input: XML through engine/knowledge/format_safety (entity declarations refused, sizes bounded; a plain
public DOCTYPE, which every MusicXML file has, is allowed and never loaded); zips through SafeZip (the safe
extractor's listing checks, per-member byte caps).

Writing: one <part> per part, measures with divisions (the least common multiple of every duration's denominator),
key / time / clef when they change, tempo directions, voices separated by <backup>, notes with type / dots / tuplet
ratios when one notehead shows the duration (otherwise tied pieces), ties, lyrics, repeat barlines and endings. Drum
parts get a percussion clef and unpitched notes, one score-instrument per drum sound (midi-unpitched).
A fretted part (Part.tuning: guitar, bass) is written on two staves, as Guitar Pro and MuseScore export it: staff 1
in standard notation (G or F clef sounding an octave lower), staff 2 a TAB staff (staff-details: lines, the tuning of
every string, the capo) whose notes carry <technical><string>/<fret>. Reading such a part keeps the TAB staff's
notes (string and fret included) and leaves out the standard staff's copy of the same notes. With tab_staff="tab"
the fretted part gets only the TAB staff.
"""
# ruff: noqa: F401

from __future__ import annotations

# Split by responsibility into: common, read, write. Every name of the old module stays importable from here: its
# imports, then its definitions (re-exports).
import bisect
import math
from fractions import Fraction
from pathlib import Path
from xml.etree import ElementTree

from engine.formats.notation.layout import CLEFS, Event, clef_from, clef_name, measure_events, staff_parts
from engine.formats.notation.model import (
    ELISION, Measure, NotationError, Note, Part, Score, ScoreBuilder, StaffGroup, Syllable, bpm_text, midi_pitch,
    XML_FORBIDDEN, notation_of, parse_fraction, parse_int, spell, split_duration,
)
from engine.formats.common.budget import check_size

from engine.formats.notation.musicxml.common import (
    BEAT_UNITS,
    HARMONY_KINDS,
    KIND_OF_SUFFIX,
    MAX_DIVISIONS,
    MAX_FILE_BYTES,
    STEPS,
)
from engine.formats.notation.musicxml.read import (
    _accidental_text,
    _add,
    _alter,
    _attributes,
    _harmony_text,
    _int,
    _local,
    _lyrics_of,
    _number,
    _part_groups,
    _part_list,
    _pitch_of,
    _read_part,
    _root_of,
    _tab_attributes_of,
    _text,
    is_musicxml_bytes,
    mxl_score_bytes,
    parse_musicxml,
    read_musicxml,
)
from engine.formats.notation.musicxml.write import (
    _clef,
    _clef_xml,
    _divisions,
    _esc,
    _event_xml,
    _group_xml,
    _harmony_xml,
    _lyric_xml,
    _part_measures,
    _shape_xml,
    _staff_streams,
    _step_alter,
    _tab_attributes,
    write_musicxml,
)
