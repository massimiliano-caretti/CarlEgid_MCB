"""The description of a song and of a songbook."""

from __future__ import annotations



from engine.formats.musician_files.chordpro.editing import sounding_key
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from engine.formats.musician_files.chordpro.songs import Song


# ---------------------------------------------------------------------------
# Description
# ---------------------------------------------------------------------------

def describe_song(song: Song, max_lyric_lines: int = 8) -> str:
    head = f'"{song.title}"' if song.title else "(no title)"
    if song.first("artist"):
        head += f" by {', '.join(song.meta['artist'])}"
    lines = [head]
    facts = []
    key = song.first("key")
    if key:
        facts.append(f"key {key}")
    if song.capo:
        facts.append(f"capo {song.capo}" + (f" (sounds in {sounding_key(song)})" if song.key_guess() else ""))
    for name in ("tempo", "time", "duration", "album", "year", "composer", "lyricist", "copyright"):
        if song.first(name):
            facts.append(f"{name} {song.first(name)}")
    if facts:
        lines.append("Details: " + ", ".join(facts))
    if not key and song.key_guess():
        lines.append(f"Key (from the first chord): {song.key_guess()}")
    sections = [s.label or s.kind.capitalize() for s in song.sections if s.kind]
    repeats = sum(1 for s in song.sections for line in s.lines if line.kind == "chorus")
    if sections:
        lines.append(f"Sections ({len(sections)}): " + ", ".join(sections[:30]) + (" ..." if len(sections) > 30 else "")
                     + (f"; the chorus repeated {repeats} time(s)" if repeats else ""))
    chords = song.chords()
    lines.append(f"Chords ({len(chords)} different, {song.chord_count()} placed): " + " ".join(chords[:60])
                 + (" ..." if len(chords) > 60 else ""))
    if song.defines:
        lines.append("Chord shapes defined in the file: " + "; ".join(f"{n} {f.text()}" for n, f in list(song.defines.items())[:20]))
    lyric_lines = [line.lyric.strip() for s in song.sections for line in s.lines if line.kind == "lyrics" and line.lyric.strip()]
    lines.append(f"Lyric lines: {len(lyric_lines)}")
    if lyric_lines:
        lines.append("Beginning: " + " / ".join(lyric_lines[:max_lyric_lines]))
    tabs = sum(1 for s in song.sections if s.kind == "tab")
    if tabs:
        lines.append(f"Tablature sections: {tabs}")
    if song.warnings:
        lines.append("Notes on reading: " + "; ".join(song.warnings[:6]))
    return "\n".join(lines)


def describe_songbook(songs: list[Song], name: str) -> str:
    if len(songs) == 1:
        return f"ChordPro chord sheet {name}: " + describe_song(songs[0])
    parts = [f"ChordPro songbook {name}: {len(songs)} songs: "
             + "; ".join(f"{i + 1}. {s.title or '(no title)'}" for i, s in enumerate(songs[:60]))
             + (" ..." if len(songs) > 60 else "")]
    for number, song in enumerate(songs[:5], 1):
        parts.append(f"\n--- Song {number} ---\n" + describe_song(song, 4))
    return "\n".join(parts)


def short_description(songs: list[Song]) -> str:
    song = songs[0]
    pieces = ["ChordPro " + ("chord sheet" if len(songs) == 1 else f"songbook ({len(songs)} songs, the first:")]
    if song.title:
        pieces.append(f'"{song.title}"' + (f" by {song.first('artist')}" if song.first("artist") else ""))
    if song.key_guess():
        pieces.append(f"key {song.key_guess()}")
    if song.capo:
        pieces.append(f"capo {song.capo}")
    chords = song.chords()
    pieces.append(f"{len(chords)} chords (" + " ".join(chords[:8]) + (" ..." if len(chords) > 8 else "") + ")")
    sections = [s for s in song.sections if s.kind]
    if sections:
        pieces.append(f"{len(sections)} sections")
    return ", ".join(pieces) + (")" if len(songs) > 1 else "")
