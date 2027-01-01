"""Plain "chords over lyrics" text: recognising it, reading it into a song and writing it back."""

from __future__ import annotations

import re

from engine.formats.musician_files.chords import (
    parse_chord,
)

from engine.formats.musician_files.chordpro.songs import ChordProError, Line, MAX_SONG_LINES, Section, Segment, Song


# ---------------------------------------------------------------------------
# Plain "chords over lyrics" text
# ---------------------------------------------------------------------------

CHORD_LINE_EXTRAS = {"|", "||", "-", "/", "%", "x2", "x3", "x4", "(x2)", "(x3)", "(x4)", "n.c.", "nc", "*"}
HEADING_RE = re.compile(r"^\s*\[?\s*(intro|verse|chorus|refrain|pre-?chorus|bridge|outro|solo|interlude|coda|"
                        r"strofa|ritornello|ponte|instrumental|hook|tag|ending|couplet|estribillo|strophe)"
                        r"\s*(\d*)\s*\]?\s*:?\s*$", re.IGNORECASE)
SECTION_KIND = {"verse": "verse", "strofa": "verse", "couplet": "verse", "strophe": "verse", "chorus": "chorus",
                "refrain": "chorus", "ritornello": "chorus", "estribillo": "chorus", "hook": "chorus",
                "bridge": "bridge", "ponte": "bridge"}


def is_chord_line(line: str) -> bool:
    tokens = line.split()
    if not tokens:
        return False
    chords = [t for t in tokens if parse_chord(t.strip("()")) is not None]
    others = [t for t in tokens if parse_chord(t.strip("()")) is None and t.lower() not in CHORD_LINE_EXTRAS]
    return bool(chords) and not others


def _merge(chord_line: str, lyric: str) -> list[Segment]:
    positions = [(m.start(), m.group(0)) for m in re.finditer(r"\S+", chord_line)
                 if parse_chord(m.group(0).strip("()")) is not None]
    if not positions:
        return [Segment("", lyric)]
    width = max(len(lyric), positions[-1][0] + 1)
    padded = lyric.ljust(width)
    segments = [Segment("", padded[:positions[0][0]])] if positions[0][0] > 0 else []
    for index, (column, chord) in enumerate(positions):
        end = positions[index + 1][0] if index + 1 < len(positions) else len(padded)
        segments.append(Segment(chord.strip("()"), padded[column:end]))
    if segments:
        segments[-1].text = segments[-1].text.rstrip()
    return [s for s in segments if s.chord or s.text]


def from_chords_over_lyrics(text: str, title: str = "") -> Song:
    """A plain chord sheet (chord lines over lyric lines, [Chorus] headings) read as a ChordPro song."""
    song = Song()
    if title:
        song.meta["title"] = [title]
    section = Section()
    song.sections.append(section)
    lines = text.replace("\r\n", "\n").split("\n")[:MAX_SONG_LINES]
    index = 0
    while index < len(lines):
        line = lines[index].rstrip()
        heading = HEADING_RE.match(line)
        if heading:
            word = heading.group(1).lower()
            kind = SECTION_KIND.get(word, "verse" if word not in ("intro", "outro", "solo", "interlude", "coda",
                                                                    "instrumental", "ending", "tag") else "")
            label = line.strip().strip("[]:").strip()
            section = Section(kind or "part", label)
            song.sections.append(section)
        elif is_chord_line(line):
            following = lines[index + 1].rstrip() if index + 1 < len(lines) else ""
            if following.strip() and not is_chord_line(following) and not HEADING_RE.match(following):
                section.lines.append(Line("lyrics", _merge(line, following)))
                index += 1
            else:
                section.lines.append(Line("lyrics", _merge(line, "")))
        elif not line.strip():
            section.lines.append(Line("empty"))
        else:
            section.lines.append(Line("lyrics", [Segment("", line)]))
        index += 1
    song.sections = [s for s in song.sections if s.lines or s.kind]
    if not song.chords():
        raise ChordProError("no chord lines found (a chord sheet has lines made of chord symbols over the lyrics)")
    return song


def chords_over_lyrics_line(line: Line) -> list[str]:
    """[chord line, lyric line] of a lyrics line (one line when it has no chords or no text)."""
    if not any(s.chord for s in line.segments):
        return [line.lyric]
    chords, lyric = "", ""
    for segment in line.segments:
        if segment.chord:
            column = len(lyric)
            if len(chords) > column:                       # the previous chord is still being written: pad the lyrics
                lyric += (" " if not lyric.endswith(" ") and segment.text[:1] not in (" ", "") else "") \
                    + " " * (len(chords) - len(lyric))
                column = len(lyric)
            chords = chords.ljust(column) + segment.chord + " "
        lyric += segment.text
    chords = chords.rstrip()
    return [chords] if not lyric.strip() else [chords, lyric.rstrip()]


def to_text(song: Song) -> str:
    out: list[str] = []
    if song.title:
        out.append(song.title)
    details = [v for v in (song.first("subtitle"), song.first("artist")) if v]
    if details:
        out.append(" - ".join(details))
    facts = []
    if song.first("key"):
        facts.append(f"Key: {song.first('key')}")
    if song.capo:
        facts.append(f"Capo: {song.capo}")
    if song.first("tempo"):
        facts.append(f"Tempo: {song.first('tempo')}")
    if facts:
        out.append("  ".join(facts))
    if out:
        out.append("")
    for section in song.sections:
        if section.kind or section.label:
            out.append(f"[{section.label or section.kind.capitalize()}]")
        for line in section.lines:
            if line.kind == "lyrics":
                out += chords_over_lyrics_line(line)
            elif line.kind == "comment":
                out.append(f"({line.text})")
            elif line.kind == "chorus":
                out.append(f"[{line.text or 'Chorus'}]")
            elif line.kind == "raw":
                out.append(line.text)
            else:
                out.append("")
        out.append("")
    return "\n".join(out).rstrip() + "\n"
