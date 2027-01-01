"""
What every tablature reader produces (Guitar Pro 3-7, ASCII tabs, the JSON of convert_tablature): a notation Score
(engine/formats/notation: measures, parts, notes; a fretted part has its tuning and capo and each note the string and fret
of each pitch) plus what the score model has no place for: the file's format and version, its text fields, the
markers / sections and the tracks' details.

describe_tab() is the readable description (inspect_file, summarize_document): the file's details, the tracks with
their tuning and capo, the markers, then engine/formats/notation's description of the score (measures, time / key / tempo,
repeats, played length, note listing) and a short tab listing of the first measures of the first fretted track.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from fractions import Fraction

from engine.formats.notation.model import Score

NOTE_NAMES = ("C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B")
STANDARD_TUNINGS = {
    (40, 45, 50, 55, 59, 64): "standard E", (38, 45, 50, 55, 59, 64): "drop D", (38, 43, 48, 53, 57, 62): "D standard",
    (39, 44, 49, 54, 58, 63): "Eb standard", (38, 45, 50, 55, 57, 62): "DADGAD", (38, 43, 50, 55, 59, 62): "open G",
    (40, 47, 52, 56, 59, 64): "open E", (38, 45, 50, 54, 57, 62): "open D", (28, 33, 38, 43): "bass standard E",
    (23, 28, 33, 38, 43): "5-string bass B", (35, 40, 45, 50, 55, 59, 64): "7-string B",
    (67, 60, 64, 69): "ukulele GCEA",
}


class TabError(ValueError):
    """A tablature that cannot be read or written; the text says why."""


@dataclass
class TabFile:
    score: Score
    format: str                                    # "Guitar Pro 5", "Guitar Pro 6 (.gpx)", "ASCII tab", ...
    version: str = ""
    info: dict[str, str] = field(default_factory=dict)       # artist, album, words, music, copyright, tab, ...
    markers: list[tuple[str, str]] = field(default_factory=list)   # (measure number, text)
    lyrics: str = ""


def note_name(pitch: int) -> str:
    return f"{NOTE_NAMES[pitch % 12]}{pitch // 12 - 1}"


def tuning_text(tuning: tuple[int, ...]) -> str:
    names = " ".join(note_name(p) for p in tuning)
    known = STANDARD_TUNINGS.get(tuple(tuning))
    return f"{names} ({known})" if known else names


def ascii_listing(score: Score, part_index: int, max_measures: int = 4, width: int = 100) -> str:
    """The first measures of a fretted part as ASCII tab (one column per sixteenth)."""
    part = score.parts[part_index]
    strings = len(part.tuning)
    if not strings:
        return ""
    measures = score.measures[:max_measures]
    rows = [[] for _ in range(strings)]                # string 1 (highest) first
    for measure in measures:
        steps = max(1, int(measure.length * 4))
        cells = [["-"] * steps for _ in range(strings)]
        for note in part.notes:
            if measure.start <= note.start < measure.start + measure.length:
                column = min(steps - 1, int((note.start - measure.start) * 4))
                for _, string, fret in note.frets:
                    if 1 <= string <= strings:
                        cells[string - 1][column] = str(fret)
        for s in range(strings):
            text = ""
            for cell in cells[s]:
                text += cell + ("" if len(cell) > 1 else "-")
            rows[s].append(text)
    names = [note_name(p)[:-1] for p in reversed(part.tuning)]
    lines = [f"{names[s]:<2}|" + "|".join(rows[s]) + "|" for s in range(strings)]
    return "\n".join(line[:width] + ("..." if len(line) > width else "") for line in lines)


def describe_tab(tab: TabFile, name: str, max_measures: int = 16) -> str:
    from engine.formats.notation.describe import describe_score

    score = tab.score
    lines = [f"Tablature file {name} ({tab.format}" + (f" {tab.version}" if tab.version else "") + ")"]
    info = ", ".join(f"{key} {value}" for key, value in tab.info.items() if value)
    if info:
        lines.append("Details: " + info)
    lines.append(f"Tracks ({len(score.parts)}):")
    for part in score.parts:
        if part.drums:
            what = "drums"
        elif part.tuning:
            what = f"{len(part.tuning)} strings, tuning {tuning_text(part.tuning)}" + (f", capo {part.capo}" if part.capo else "")
        else:
            what = "no tablature"
        lines.append(f"- {part.name}: {what}, {len(part.notes)} notes/chords")
    if tab.markers:
        lines.append("Markers: " + "; ".join(f"measure {m}: {t}" for m, t in tab.markers[:30])
                     + (f" (and {len(tab.markers) - 30} more)" if len(tab.markers) > 30 else ""))
    if tab.lyrics.strip():
        text = " ".join(tab.lyrics.split())
        lines.append("Lyrics: " + text[:300] + ("..." if len(text) > 300 else ""))
    lines.append("Score: " + describe_score(score, max_measures))
    fretted = next((i for i, p in enumerate(score.parts) if p.tuning and not p.drums and p.notes), None)
    if fretted is not None:
        listing = ascii_listing(score, fretted)
        if listing:
            lines.append(f"Tab of '{score.parts[fretted].name}', first measures (one column per sixteenth):\n{listing}")
    return "\n".join(lines)


def short_description(tab: TabFile) -> str:
    score = tab.score
    pieces = [tab.format]
    if score.title:
        pieces.append(f'"{score.title}"' + (f" by {tab.info['artist']}" if tab.info.get("artist") else ""))
    pieces.append(f"{len(score.parts)} track{'s' if len(score.parts) != 1 else ''} ("
                  + ", ".join(p.name for p in score.parts[:6]) + (", ..." if len(score.parts) > 6 else "") + ")")
    pieces.append(f"{len(score.measures)} measures")
    first = score.measures[0] if score.measures else None
    if first is not None:
        pieces.append(f"{first.time[0]}/{first.time[1]}")
        if first.tempos:
            pieces.append(f"{first.tempos[0][1]:g} bpm")
    fretted = next((p for p in score.parts if p.tuning and not p.drums), None)
    if fretted is not None:
        pieces.append(f"tuning {tuning_text(fretted.tuning)}")
    return ", ".join(pieces)


def beats_of(value: int, dotted: bool = False, double_dotted: bool = False, tuplet: tuple[int, int] | None = None) -> Fraction:
    """Quarter-note beats of a note value 1 (whole), 2, 4, 8... with dots and a tuplet (actual, normal)."""
    beats = Fraction(4, max(1, value))
    if dotted:
        beats *= Fraction(3, 2)
    if double_dotted:
        beats *= Fraction(7, 4)
    if tuplet and tuplet[0] > 0 and tuplet[1] > 0:
        beats *= Fraction(tuplet[1], tuplet[0])
    return beats
