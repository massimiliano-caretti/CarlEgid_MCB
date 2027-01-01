"""The ChordPro song model and its reading: directives, chord segments, chord definitions, songbooks."""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace

from engine.formats.musician_files.chords import (
    Fingering, make_fingering, parse_chord, transpose_chord,
)

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    pass

CHORDPRO_SUFFIXES = (".cho", ".chopro", ".chordpro", ".crd")
MAX_SONG_LINES = 50_000
MAX_SONGS = 2_000

ABBREVIATIONS = {
    "t": "title", "st": "subtitle", "c": "comment", "ci": "comment_italic", "cb": "comment_box", "soc": "start_of_chorus",
    "eoc": "end_of_chorus", "sov": "start_of_verse", "eov": "end_of_verse", "sob": "start_of_bridge",
    "eob": "end_of_bridge", "sot": "start_of_tab", "eot": "end_of_tab", "sog": "start_of_grid", "eog": "end_of_grid",
    "np": "new_page", "npp": "new_physical_page", "ns": "new_song", "g": "grid", "ng": "no_grid",
    "colb": "column_break", "col": "columns",
}
META_KEYS = ("title", "sorttitle", "subtitle", "artist", "composer", "lyricist", "arranger", "album", "year", "key",
             "capo", "tempo", "time", "duration", "copyright", "tag")
COMMENT_KINDS = ("comment", "comment_italic", "comment_box", "highlight")
RAW_SECTIONS = ("tab", "grid")
DIRECTIVE_RE = re.compile(r"^\{\s*([A-Za-z_][\w-]*)\s*(?::\s*(.*?)|\s+(.*?))?\s*\}\s*$")
LABEL_RE = re.compile(r'^label\s*=\s*"([^"]*)"\s*$')
CHORD_IN_LINE = re.compile(r"\[([^\]\n]{0,40})\]")


class ChordProError(ValueError):
    """A chord sheet that cannot be read or written; the text says why."""


@dataclass
class Segment:
    chord: str                                     # "" = no chord over this piece of text
    text: str


@dataclass
class Line:
    kind: str                                      # lyrics | comment | raw (tab / grid line) | empty | chorus
    segments: list[Segment] = field(default_factory=list)
    text: str = ""                                 # a comment's text, a raw line, a {chorus} label
    style: str = ""                                # comment, comment_italic, comment_box

    @property
    def lyric(self) -> str:
        return "".join(s.text for s in self.segments)


@dataclass
class Section:
    kind: str = ""                                 # "" (outside sections), verse, chorus, bridge, tab, grid, ...
    label: str = ""
    lines: list[Line] = field(default_factory=list)


@dataclass
class Song:
    meta: dict[str, list[str]] = field(default_factory=dict)
    sections: list[Section] = field(default_factory=list)
    defines: dict[str, Fingering] = field(default_factory=dict)
    other_directives: list[tuple[str, str]] = field(default_factory=list)   # kept when written back
    warnings: list[str] = field(default_factory=list)

    def first(self, key: str) -> str:
        values = self.meta.get(key) or []
        return values[0] if values else ""

    @property
    def title(self) -> str:
        return self.first("title")

    @property
    def capo(self) -> int:
        try:
            return max(0, min(24, int(float(self.first("capo") or 0))))
        except (ValueError, OverflowError):              # "inf" is a float, not an integer
            return 0

    def chords(self) -> list[str]:
        """Chord names in the order they first appear."""
        seen: dict[str, None] = {}
        for section in self.sections:
            for line in section.lines:
                for segment in line.segments:
                    if segment.chord and parse_chord(segment.chord) is not None:
                        seen.setdefault(segment.chord, None)
        return list(seen)

    def chord_count(self) -> int:
        return sum(1 for s in self.sections for line in s.lines for seg in line.segments if seg.chord)

    def key_guess(self) -> str:
        """The {key}, else the first chord (a song usually starts on its tonic)."""
        key = self.first("key")
        if key and parse_chord(key) is not None:
            return key
        for name in self.chords():
            chord = parse_chord(name)
            if chord is not None:
                return chord.root_text + ("m" if chord.minor else "")
        return ""


# ---------------------------------------------------------------------------
# Reading
# ---------------------------------------------------------------------------

def _directive(line: str) -> tuple[str, str] | None:
    match = DIRECTIVE_RE.match(line.strip())
    if not match:
        return None
    value = (match.group(2) if match.group(2) is not None else match.group(3)) or ""
    base = match.group(1).lower().split("-")[0]       # {title-guitar: ...}: the selector is dropped
    base = ABBREVIATIONS.get(base, base)
    return base, value.strip()


def parse_segments(text: str) -> list[Segment]:
    segments: list[Segment] = []
    position = 0
    chord = ""
    for match in CHORD_IN_LINE.finditer(text):
        piece = text[position:match.start()]
        if piece or chord:
            segments.append(Segment(chord, piece))
        chord = match.group(1).strip()
        position = match.end()
    tail = text[position:]
    if tail or chord:
        segments.append(Segment(chord, tail))
    if not segments:
        segments.append(Segment("", text))
    return segments


def _define(value: str) -> tuple[str, Fingering] | None:
    """{define: Am base-fret 1 frets x 0 2 2 1 0 [fingers ...]} or the old {define: Am 1 x 0 2 2 1 0}."""
    words = value.replace(":", " ").split()
    if len(words) < 3:
        return None
    name, rest = words[0], [w.lower() for w in words[1:]]
    base = 1
    frets: list[int] = []
    if "frets" in rest:
        if "base-fret" in rest:
            try:
                base = int(rest[rest.index("base-fret") + 1])
            except (ValueError, IndexError):
                base = 1
        for word in rest[rest.index("frets") + 1:]:
            if word in ("x", "n", "-1"):
                frets.append(-1)
            elif word.isdigit():
                frets.append(int(word))
            else:
                break
    else:
        try:
            base = int(rest[0])
        except ValueError:
            return None
        for word in rest[1:]:
            if word in ("x", "n", "-", "-1"):
                frets.append(-1)
            elif word.isdigit():
                frets.append(int(word))
    if not 2 <= len(frets) <= 12 or not 1 <= base <= 24:
        return None
    absolute = tuple(f if f <= 0 else f + base - 1 for f in frets)
    return name, replace(make_fingering(absolute, "defined"), base_fret=base)


def parse_songbook(text: str) -> list[Song]:
    """Every song of a ChordPro text ({new_song} separates them)."""
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    if len(lines) > MAX_SONG_LINES:
        raise ChordProError(f"too many lines for a chord sheet ({len(lines):,}, limit {MAX_SONG_LINES:,})")
    songs: list[Song] = [Song()]
    section = Section()
    songs[0].sections.append(section)
    shift = 0
    for raw in lines:
        song = songs[-1]
        stripped = raw.strip()
        if stripped.startswith("#") and section.kind not in RAW_SECTIONS:
            continue
        directive = _directive(stripped) if stripped.startswith("{") else None
        if directive is None:
            if section.kind in RAW_SECTIONS:
                section.lines.append(Line("raw", text=raw.rstrip()))
            elif not stripped:
                section.lines.append(Line("empty"))
            else:
                segments = parse_segments(raw.rstrip())
                if shift:
                    segments = [Segment(transpose_chord(s.chord, shift) if s.chord else "", s.text) for s in segments]
                section.lines.append(Line("lyrics", segments))
            continue
        name, value = directive
        if name == "new_song":
            if len(songs) >= MAX_SONGS:
                raise ChordProError(f"too many songs in one file (limit {MAX_SONGS:,})")
            songs.append(Song())
            section = Section()
            songs[-1].sections.append(section)
            shift = 0
        elif name in META_KEYS:
            song.meta.setdefault(name, []).append(value)
        elif name == "meta":
            key, _, rest = value.partition(" ")
            if key:
                song.meta.setdefault(key.lower(), []).append(rest.strip())
        elif name.startswith("start_of_"):
            label = value
            match = LABEL_RE.match(value)
            if match:
                label = match.group(1)
            section = Section(name[len("start_of_"):], label)
            song.sections.append(section)
        elif name.startswith("end_of_"):
            section = Section()
            song.sections.append(section)
        elif name in COMMENT_KINDS:
            section.lines.append(Line("comment", text=value, style=name))
        elif name == "chorus":
            section.lines.append(Line("chorus", text=value))
        elif name == "define" or name == "chord":
            found = _define(value)
            if found:
                song.defines[found[0]] = found[1]
            elif name == "define":
                song.warnings.append(f"chord definition not understood: {value[:60]}")
        elif name == "transpose":
            try:
                shift = int(value or 0)
            except ValueError:
                song.warnings.append(f"transpose value not a number: {value[:20]}")
            else:
                song.warnings.append(f"{{transpose: {shift}}} applied to the chords after it")
        else:
            song.other_directives.append((name, value))
    for song in songs:
        for section in song.sections:          # blank lines around a section are layout, not content
            kept = [index for index, line in enumerate(section.lines) if line.kind != "empty"]
            section.lines = section.lines[kept[0]:kept[-1] + 1] if kept else []
        song.sections = [s for s in song.sections if s.lines or s.kind]
    songs = [s for s in songs if s.meta or any(sec.lines for sec in s.sections)]
    if not songs:
        raise ChordProError("no song in the text (no lyrics, chords or directives)")
    return songs


def looks_like_chordpro(text: str) -> bool:
    head = text[:20000]
    if re.search(r"^\s*\{\s*(title|t|start_of_\w+|soc|sov|artist|key|capo)\s*[:}\s]", head, re.MULTILINE | re.IGNORECASE):
        return True
    placed = [m.group(1) for m in CHORD_IN_LINE.finditer(head)]
    return len(placed) >= 3 and sum(1 for c in placed if parse_chord(c)) >= 0.7 * len(placed)
