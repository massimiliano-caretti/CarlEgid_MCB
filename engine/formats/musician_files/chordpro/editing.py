"""Writing ChordPro, transposition and capo."""

from __future__ import annotations

from dataclasses import replace

from engine.formats.musician_files.chords import (
    flat_key, interval_between, parse_chord, transpose_chord, transpose_key,
)

from engine.formats.musician_files.chordpro.songs import ChordProError, META_KEYS, Segment
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from engine.formats.musician_files.chordpro.songs import Song


# ---------------------------------------------------------------------------
# Writing ChordPro
# ---------------------------------------------------------------------------

def _value(text: str) -> str:
    return text.replace("{", "(").replace("}", ")").replace("\n", " ")


def write_song(song: Song) -> str:
    out: list[str] = []
    for key in META_KEYS:
        for value in song.meta.get(key, []):
            out.append(f"{{{key}: {_value(value)}}}")
    for key, values in song.meta.items():
        if key not in META_KEYS:
            for value in values:
                out.append(f"{{meta: {key} {_value(value)}}}")
    for name, value in song.other_directives:
        out.append(f"{{{name}: {_value(value)}}}" if value else f"{{{name}}}")
    for name, fingering in song.defines.items():
        base = fingering.base_fret
        frets = " ".join("x" if f < 0 else str(f if f == 0 else f - base + 1) for f in fingering.frets)
        out.append(f"{{define: {name} base-fret {base} frets {frets}}}")
    if out:
        out.append("")
    for section in song.sections:
        if section.kind:
            out.append(f"{{start_of_{section.kind}" + (f": {_value(section.label)}" if section.label else "") + "}")
        for line in section.lines:
            if line.kind == "lyrics":
                out.append("".join((f"[{s.chord}]" if s.chord else "") + s.text for s in line.segments))
            elif line.kind == "comment":
                out.append(f"{{{line.style or 'comment'}: {_value(line.text)}}}")
            elif line.kind == "chorus":
                out.append("{chorus" + (f": {_value(line.text)}" if line.text else "") + "}")
            elif line.kind == "raw":
                out.append(line.text)
            else:
                out.append("")
        if section.kind:
            out.append(f"{{end_of_{section.kind}}}")
            out.append("")
    while out and not out[-1]:
        out.pop()
    return "\n".join(out) + "\n"


def write_songbook(songs: list[Song]) -> str:
    return "\n{new_song}\n\n".join(write_song(song) for song in songs)


# ---------------------------------------------------------------------------
# Transposition and capo
# ---------------------------------------------------------------------------

def _map_chords(song: Song, change) -> Song:
    sections = []
    for section in song.sections:
        lines = []
        for line in section.lines:
            if line.kind == "lyrics":
                line = replace(line, segments=[Segment(change(s.chord) if s.chord else "", s.text) for s in line.segments])
            lines.append(line)
        sections.append(replace(section, lines=lines))
    return replace(song, sections=sections, meta={k: list(v) for k, v in song.meta.items()}, warnings=list(song.warnings))


def transpose(song: Song, semitones: int, flats: bool | None = None) -> Song:
    """Every chord and the key moved by semitones (the capo kept)."""
    if semitones % 12 == 0:
        return song
    key = song.first("key")
    has_key = bool(key) and parse_chord(key) is not None
    guess = song.key_guess()
    new_key, key_flats = transpose_key(guess, semitones) if guess else ("", None)
    spelling = flats if flats is not None else key_flats
    moved = _map_chords(song, lambda chord: transpose_chord(chord, semitones, spelling))
    if has_key:
        moved.meta["key"] = [new_key]
    if song.defines:
        moved.defines = {}
        moved.warnings.append("the song's own chord definitions were dropped (they name the chords before the transposition)")
    return moved


def set_capo(song: Song, capo: int) -> Song:
    """The same sound with the capo on another fret: the shapes move by (old capo - new capo)."""
    capo = max(0, min(12, int(capo)))
    moved = transpose(song, song.capo - capo)
    moved = replace(moved, meta={k: list(v) for k, v in moved.meta.items()})
    if capo:
        moved.meta["capo"] = [str(capo)]
    else:
        moved.meta.pop("capo", None)
    return moved


def sounding_key(song: Song) -> str:
    key = song.key_guess()
    if not key:
        return ""
    return transpose_key(key, song.capo)[0] if song.capo else key


def to_key(song: Song, target: str) -> Song:
    current = sounding_key(song)
    if not current:
        raise ChordProError("the song has no key and no chords: nothing to transpose")
    if parse_chord(target) is None:
        raise ChordProError(f"'{target}' is not a key (use e.g. G, Em, Bb)")
    semitones = interval_between(current, target)
    moved = transpose(song, semitones, flat_key(target) if not song.capo else None)
    return moved
