"""
Humdrum **kern (.krn): reading and writing, with the lyrics in **text / **silbe spines.

A Humdrum file is a table: tab-separated spines (columns), one line per moment. Records: !!!OTL / !!!COM reference
records (title, composer), comments (!), interpretations (*), bar lines (=), data lines and null tokens (.).

Reading. Each **kern spine is a staff's voice; spines tagged with the same *staffN are the voices of one part, a
spine split with *^ gives its sub-spines as voices too (joined again by *v, ended by *-). A **text or **silbe spine
holds the lyrics of the nearest **kern spine to its left: the first such spine verse 1, the next one verse 2...
("Glo-" begins a word, "-ri-" goes on, "-ry" ends it, a space or the undertie joins two syllables on one note).
Interpretations: *I"Name (the part name), *clefG2 / *clefGv2 / *clefF4 / *clefC3, *k[f#c#] (key signature),
*M3/4 (meter), *MM120 (tempo). Tokens: the duration (reciprocal: 4 = a quarter, 8. = a dotted eighth, 12 = an
eighth-note triplet, 0 = a breve, 3%2 = rational), the pitch (c = middle C, cc an octave higher, C an octave lower;
# and - for sharps and flats: kern pitches are absolute), r = rest, [ _ ] = ties, chords as tokens separated by
spaces; grace notes (q) take no time and are left out. The time of a line is where the earliest sounding note of any
spine ends. Bar lines =N make the measures (=:|! and !|: the repeats), the parts are listed from the top staff
(Humdrum puts the lowest staff in the first spine).

Writing: the reference records, one **kern spine per voice of each staff (lowest staff first, *staffN, *I"name,
the clef, *k[...], *M, *MM) with a **text spine per verse after it, one line per moment where any voice starts a
note or rest, bar lines =N (repeat signs, == at the end), key and meter changes, *- at the end. Chord symbols are
not written (Humdrum keeps them in its own harmony spines).
"""
# ruff: noqa: F401

from __future__ import annotations

# Split by responsibility into: read, write. Every name of the old module stays importable from here: its imports,
# then its definitions (re-exports).
import bisect
import re
from fractions import Fraction
from pathlib import Path

from engine.formats.notation.layout import Event, clef_name, measure_events, staff_parts
from engine.formats.notation.model import (
    ELISION, Measure, NotationError, Note, Part, Score, Syllable, bpm_text, measures_by_end, measures_from_bars, spell,
    split_duration,
)
from engine.formats.common.budget import check_size

from engine.formats.notation.kern.read import (
    CLEF_TOKENS,
    FLATS,
    KERN_CLEFS,
    KERN_TOKEN,
    MAX_FILE_BYTES,
    MAX_SPINES,
    SHARPS,
    _Spine,
    _attach_texts,
    _build,
    _decoration_groups,
    _duration,
    _kern_event,
    _key,
    _manipulate,
    _pitch,
    _set_lyric,
    parse_kern,
    read_kern,
)
from engine.formats.notation.kern.write import (
    _Column,
    _decoration,
    _fill,
    _kern_pitch,
    _key_token,
    _one_line,
    _recip,
    _text_token,
    write_kern,
)
