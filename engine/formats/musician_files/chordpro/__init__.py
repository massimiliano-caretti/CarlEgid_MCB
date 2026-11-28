"""
ChordPro (.cho, .chopro, .chordpro, .crd): lyrics with chords in brackets, directives in braces.

Reading. A line "{name: value}" (or "{name value}", or "{start_of_verse label="Verse 1"}") is a directive: metadata
(title / t, subtitle / st, artist, composer, lyricist, album, year, key, capo, tempo, time, duration, copyright,
meta: name value...), section starts and ends (start_of_chorus / soc, start_of_verse / sov, start_of_bridge / sob,
start_of_tab / sot, start_of_grid / sog and any start_of_<name>), comments (comment / c, comment_italic / ci,
comment_box / cb), {chorus} (the chorus again), {define: Am base-fret 1 frets x 0 2 2 1 0} chord shapes (the old
"{define: Am 1 x 0 2 2 1 0}" too), {new_song} / {ns} between the songs of one file, and {transpose: n}, applied to
the chords that follow it. A selector suffix ({title-guitar: ...}) is accepted. "#" lines are comments. Other lines
are lyrics where "[Am]" puts a chord over the syllable after it; lines inside a tab or grid section are kept as they
are.

Writing gives back a normalised ChordPro file (metadata first, then the chord definitions and the sections), and a
plain "chords over lyrics" text (the format of most chord sheets on the web: the chord line above its lyric line,
the lyrics padded where two chords would touch). from_chords_over_lyrics() reads that plain format back into a
ChordPro song: a line made only of chord symbols is put over the line after it, "[Chorus]" / "Verse 2:" headings
start sections.

Transposition (transpose): every chord and the key move by semitones, spelled for the new key. Capo (set_capo):
the song keeps sounding the same while the shapes change (capo 0 = the chords as they sound). to_key: the semitones
between the key the song sounds in (key + capo) and the wanted one. Chord definitions of the moved chords no longer
match their names and are dropped (the diagrams are searched again).
"""
# ruff: noqa: F401

from __future__ import annotations

# Split by responsibility into: songs, editing, description, plain_text. Every name of the old module stays
# importable from here: its imports, then its definitions (re-exports).
import re
from dataclasses import dataclass, field, replace

from engine.formats.musician_files.chords import (
    Fingering, flat_key, interval_between, make_fingering, parse_chord, transpose_chord, transpose_key,
)

from engine.formats.musician_files.chordpro.songs import (
    ABBREVIATIONS,
    CHORDPRO_SUFFIXES,
    CHORD_IN_LINE,
    COMMENT_KINDS,
    ChordProError,
    DIRECTIVE_RE,
    LABEL_RE,
    Line,
    MAX_SONGS,
    MAX_SONG_LINES,
    META_KEYS,
    RAW_SECTIONS,
    Section,
    Segment,
    Song,
    _define,
    _directive,
    looks_like_chordpro,
    parse_segments,
    parse_songbook,
)
from engine.formats.musician_files.chordpro.editing import (
    _map_chords,
    _value,
    set_capo,
    sounding_key,
    to_key,
    transpose,
    write_song,
    write_songbook,
)
from engine.formats.musician_files.chordpro.description import (
    describe_song,
    describe_songbook,
    short_description,
)
from engine.formats.musician_files.chordpro.plain_text import (
    CHORD_LINE_EXTRAS,
    HEADING_RE,
    SECTION_KIND,
    _merge,
    chords_over_lyrics_line,
    from_chords_over_lyrics,
    is_chord_line,
    to_text,
)
