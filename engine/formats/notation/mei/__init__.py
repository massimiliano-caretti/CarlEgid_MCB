"""
MEI (Music Encoding Initiative, .mei): reading and writing the common Western notation subset, lyrics included.

Reading. The header gives the title (titleStmt/title) and the composer (persName / composer with the composer
role). The first <scoreDef> (and later ones, as changes) gives the key (key.sig "2s" / "3f", or <keySig sig>), the
meter (meter.count / meter.unit, or <meterSig>) and, through its <staffGrp> tree, the staves: each <staffDef> (n,
label, clef.shape / clef.line / clef.dis, or a <clef> child) is a part, except a brace group of two unlabelled
staves under one label, which is one two-staff part (a piano). Groups with a bracket or a brace become the score's
staff groups. The music: <section> / <ending n> / <measure n left right> (rptstart, rptend, rptboth, end) / <staff n>
/ <layer n> (the voice), and in a layer <note> (pname, oct, dur, dots, accid / accid.ges or an <accid> child, tie
i / m / t), <chord>, <rest>, <mRest>, <space>, <mSpace>, <tuplet num numbase>, <beam> and other containers read
through; grace notes take no time and are left out. A note without an accidental takes the key signature and the
accidentals already met in the measure. Lyrics: <verse n> / <syl wordpos con> (wordpos i / m / t = begin / middle /
end; con d = a hyphen follows, u = an extender; two syl joined by con b / t = an elision). In a measure, <harm
tstamp> is a chord symbol and <tempo mm mm.unit / midi.bpm> a tempo.

Writing (MEI 5.0): the header, one scoreDef with the key, meter and the staff groups (bracket / brace, a two-staff
part as a brace group with its label), measures with their staves, layers, notes (accid where the key or the measure
does not already give the alteration, accid.ges otherwise), chords, rests, tuplets, ties, verses with syl wordpos /
con, harm and tempo, repeat bar lines and endings, a scoreDef wherever the key or the meter changes.

Untrusted input: the XML goes through engine/knowledge/format_safety.safe_xml (entity declarations refused, bounded
size); the notes are counted against the reader's limit.
"""
# ruff: noqa: F401

from __future__ import annotations

# Split by responsibility into: common, read, write. Every name of the old module stays importable from here: its
# imports, then its definitions (re-exports).
import bisect
from fractions import Fraction
from pathlib import Path
from xml.etree import ElementTree

from engine.formats.notation.layout import CLEFS, Event, clef_from, clef_name, measure_events, staff_parts
from engine.formats.notation.lyrics import set_syllable
from engine.formats.notation.model import (
    ELISION, MAX_MEASURES, XML_FORBIDDEN, Measure, NotationError, Note, Part, Score, ScoreBuilder, StaffGroup, Syllable,
    bpm_text, key_alterations, midi_pitch, notation_of, parse_fraction, parse_int, spell, split_duration,
)
from engine.formats.common.budget import check_size

from engine.formats.notation.mei.common import (
    ACCIDENTALS, ACCIDENTAL_NAMES, CONTAINERS, DURATIONS, MAX_FILE_BYTES, MEI_NS, TYPE_DURATIONS, WORDPOS,
    WORDPOS_OF, _children, _clef_name, _definition, _first, _int, _key_of, _label, _local, is_mei_bytes,
)
from engine.formats.notation.mei.read import _Reader, _syllable, parse_mei, read_mei
from engine.formats.notation.mei.write import (
    _accidental, _clef_attributes, _esc, _key_sig, _layer, _staff_def, _staff_groups, _verses_xml, write_mei,
)
