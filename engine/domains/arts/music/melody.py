"""
A melody as timed notes (seconds), from a MIDI file, a score (MusicXML, MuseScore, ABC, MEI, Kern, Capella,
NoteWorthy: engine/formats/notation) or a short note list.

  part      which part / track: a 1-based number or a name fragment ("soprano", "voice", "melody"); default the
            first part with a lyric, else the first non-drum part with notes
  chords    a part with chords keeps its TOP note at each onset (the melody line)
  tempo     scores: their own tempo marks (the first one before any note, then the changes); none = `bpm` (default
            100); MIDI files: their tempo map (engine/formats/midi/analysis.Timing)
  note list "C4:1 D4:1 E4:2 r:1 G4:0.5" = note:beats (r = rest) at `bpm`
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path

from engine.formats.midi.theory import note_name, parse_note
from engine.domains.arts.music import MusicError

MIDI_SUFFIXES = (".mid", ".midi", ".kar", ".rmi", ".smf")
DEFAULT_BPM = 100.0
MAX_NOTES = 20000


@dataclass
class TargetNote:
    start: float                  # seconds
    duration: float
    midi: int
    lyric: str = ""

    @property
    def end(self) -> float:
        return self.start + self.duration


@dataclass
class Melody:
    notes: list[TargetNote]
    part: str
    source: str
    key: str = ""

    @property
    def low(self) -> int:
        return min(n.midi for n in self.notes)

    @property
    def high(self) -> int:
        return max(n.midi for n in self.notes)

    @property
    def flats(self) -> bool:
        """The key is written with flats (the range is then spelled Bb, not A#)."""
        if not self.key:
            return False
        from engine.domains.arts.music.harmony import chord_key
        from engine.formats.musician_files.chords import flat_key

        try:
            return bool(flat_key(chord_key(self.key)))
        except MusicError:
            return False

    def summary(self) -> dict:
        flats = self.flats
        return {"part": self.part, "source": self.source, "notes": len(self.notes),
                "range": f"{note_name(self.low, flats)}-{note_name(self.high, flats)}",
                "range_midi": [self.low, self.high],
                "duration_s": round(self.notes[-1].end, 2), "key": self.key or None}


def _top_line(raw: list[tuple[float, float, int, str]]) -> list[TargetNote]:
    """The highest note of each onset, and no overlap (a note ends where the next one starts)."""
    by_start: dict[float, tuple[float, float, int, str]] = {}
    for start, duration, pitch, lyric in raw:
        key = round(start, 4)
        if key not in by_start or pitch > by_start[key][2]:
            by_start[key] = (start, duration, pitch, lyric or (by_start.get(key) or (0, 0, 0, ""))[3])
    ordered = sorted(by_start.values())
    notes = []
    for index, (start, duration, pitch, lyric) in enumerate(ordered):
        if index + 1 < len(ordered):
            duration = min(duration, ordered[index + 1][0] - start)
        if duration > 0:
            notes.append(TargetNote(float(start), float(duration), int(pitch), lyric))
    return notes


def parse_note_list(text: str, bpm: float = DEFAULT_BPM) -> Melody:
    beat = 60.0 / max(20.0, float(bpm or DEFAULT_BPM))
    position, notes = 0.0, []
    for token in str(text or "").split():
        name, _, beats = token.partition(":")
        try:
            length = float(Fraction(beats)) if beats else 1.0
        except (ValueError, ZeroDivisionError):
            raise MusicError(f"'{token}': write note:beats, e.g. C4:1 or E4:0.5 (r:1 = a rest)") from None
        if length <= 0:
            raise MusicError(f"'{token}': the length must be positive")
        if name.lower() not in ("r", "rest", "-"):
            try:
                notes.append(TargetNote(position * beat, length * beat, parse_note(name)))
            except ValueError as exc:
                raise MusicError(str(exc)) from exc
        position += length
    if not notes:
        raise MusicError("the note list has no notes")
    return Melody(notes, "note list", f"note list at {bpm:g} bpm")


def _choose(names: list[str], has_lyrics: list[bool], usable: list[bool], part: str | int | None) -> int:
    if part not in (None, ""):
        text = str(part).strip()
        if text.isdigit():
            index = int(text) - 1
            if not 0 <= index < len(names):
                raise MusicError(f"part must be 1..{len(names)}")
            return index
        for index, name in enumerate(names):
            if text.lower() in name.lower():
                return index
        raise MusicError(f"no part named '{text}' (parts: {', '.join(names)})")
    for index, flag in enumerate(has_lyrics):
        if flag and usable[index]:
            return index
    for index, flag in enumerate(usable):
        if flag:
            return index
    raise MusicError("the file has no pitched notes")


def from_midi(path: Path, part: str | int | None = None, max_bytes: int = 64 * 1024 * 1024) -> Melody:
    from engine.formats.midi.analysis import Timing, extract_notes
    from engine.formats.midi.smf import MidiError, read_midi

    try:
        midi = read_midi(path, max_bytes=max_bytes)
    except (MidiError, OSError) as exc:
        raise MusicError(f"MIDI file not read: {exc}") from exc
    timing = Timing(midi)
    notes = [n for n in extract_notes(midi) if not n.drums]
    groups = sorted({(n.track, n.channel) for n in notes})
    if not groups:
        raise MusicError("the MIDI file has no pitched notes")
    names = []
    for track, channel in groups:
        title = ""
        for event in midi.tracks[track].events:
            if event.type == "meta" and event.meta_type == 3 and event.payload:
                title = event.text().strip()
                break
        names.append(f"{title or 'track ' + str(track + 1)} (channel {channel + 1})")
    index = _choose(names, [False] * len(groups), [True] * len(groups), part)
    chosen = [n for n in notes if (n.track, n.channel) == groups[index]]
    raw = [(timing.seconds(n.start), timing.seconds(n.end) - timing.seconds(n.start), n.pitch, "") for n in chosen]
    key = ""
    if timing.keys:
        from engine.formats.midi.theory import key_name

        key = key_name(*timing.keys[0][1])
    return Melody(_top_line(raw)[:MAX_NOTES], names[index], path.name, key)


def _tempo_map(played, default_bpm: float) -> list[tuple[Fraction, float]]:
    marks = []
    for start, measure in played:
        for offset, bpm in measure.tempos:
            if bpm and bpm > 0:
                marks.append((start + offset, float(bpm)))
    if not marks or marks[0][0] > 0:
        marks.insert(0, (Fraction(0), marks[0][1] if marks else default_bpm))
    return marks


def _seconds(beat: Fraction, marks: list[tuple[Fraction, float]]) -> float:
    seconds, previous, bpm = 0.0, Fraction(0), marks[0][1]
    for start, value in marks[1:]:
        if start >= beat:
            break
        seconds += float(start - previous) * 60.0 / bpm
        previous, bpm = start, value
    return seconds + float(beat - previous) * 60.0 / bpm


def from_score(path: Path, part: str | int | None = None, bpm: float | None = None) -> Melody:
    from engine.formats.notation import NotationError, read_scores
    from engine.formats.notation.model import performed

    try:
        scores = read_scores(path)
    except NotationError as exc:
        raise MusicError(f"score not read: {exc}") from exc
    if not scores:
        raise MusicError("the file holds no score")
    score = scores[0]
    names = [p.name or f"part {i + 1}" for i, p in enumerate(score.parts)]
    index = _choose(names, [any(n.lyric or n.verses for n in p.notes) for p in score.parts],
                    [not p.drums and bool(p.notes) for p in score.parts], part)
    parts, played = performed(score)
    marks = [(Fraction(0), float(bpm))] if bpm else _tempo_map(played, DEFAULT_BPM)
    raw = []
    for note in parts[index]:
        start = _seconds(note.start, marks)
        raw.append((start, _seconds(note.start + note.duration, marks) - start, note.pitch, note.lyric))
    key = ""
    for measure in score.measures:
        if measure.key is not None:
            from engine.formats.midi.theory import key_name

            key = key_name(*measure.key)
            break
    return Melody(_top_line(raw)[:MAX_NOTES], names[index], path.name, key)


def load(path: Path | None = None, notes: str = "", part: str | int | None = None, bpm: float | None = None) -> Melody:
    """The melody of a file (MIDI or score) or of a note list."""
    if notes and not path:
        return parse_note_list(notes, bpm or DEFAULT_BPM)
    if path is None:
        raise MusicError("give the target melody: a MIDI / score file, or a note list such as 'C4:1 D4:1 E4:2'")
    path = Path(path)
    if not path.is_file():
        raise MusicError(f"{path} does not exist")
    if path.suffix.lower() in MIDI_SUFFIXES:
        melody = from_midi(path, part)
    else:
        from engine.formats.notation import is_score_file

        if not is_score_file(path):
            raise MusicError(f"{path.name}: not a MIDI file or a score CarlEgid reads (MusicXML, MuseScore, ABC, MEI, "
                             "Kern, Capella, NoteWorthy)")
        melody = from_score(path, part, bpm)
    if not melody.notes:
        raise MusicError("the chosen part has no notes")
    return melody


NOTE_RANGE = re.compile(r"^\s*([A-Ga-g][#b]?-?\d)\s*[-–]\s*([A-Ga-g][#b]?-?\d)\s*$")


def parse_range(text: str) -> tuple[int, int]:
    """'A2-E4' -> (45, 64)."""
    match = NOTE_RANGE.match(str(text or ""))
    if not match:
        raise MusicError(f"'{text}' is not a range: write it as low-high, e.g. A2-E4")
    try:
        low, high = parse_note(match.group(1)), parse_note(match.group(2))
    except ValueError as exc:
        raise MusicError(str(exc)) from exc
    if high < low:
        low, high = high, low
    return low, high
