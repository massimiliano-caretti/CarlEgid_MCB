"""
Conversions between the notation model and the other music representations of CarlEgid.

from_json(): the JSON score of create_midi (engine/formats/midi/score.py: tracks, instruments, notes, chords, sequences,
patterns) -> a notation Score: notes of the same track starting and ending together become one chord, the measures
follow the time signature. A track may also carry
  "lyrics"         "Hap-py birth-day to you" (syllables in the ABC w: syntax: spaces between notes, - inside a word,
                   _ holds a syllable over the next note, * skips a note, ~ joins two words on one note), or a list
                   of verses ["first verse", "second verse"] sung under the same notes;
  "staff"          tracks naming the same staff share it as voices 1, 2... (soprano and alto on one staff), each with
                   its own lyrics; "voice" sets the voice number;
  "clef"           treble, treble_8 (a tenor), bass, alto, tenor;
  "chord_symbols"  chord symbols over the track: [[beat, "Am"], {"beat": 4, "chord": "F"}] or one string of bars
                   "C | G | Am F | C" (the chords of a bar share it evenly);
and the score "chord_symbols" (over the first track), "layout": satb-2 / satb-4 (engine/formats/notation/choir.py) and
"piano_reduction": true.

to_midi(): a notation Score -> a format 1 MidiFile through engine/formats/midi/score.py (one track per part, General MIDI
programs, drums on channel 10, tempo map, time and key signature changes, lyric meta events). Repeats and volta
endings are unrolled and tied notes merged (model.performed). Two notes of the same pitch overlapping on a channel
are cut so that the first ends where the second starts.

from_midi(): a MidiFile -> a notation Score: one part per (track, channel) that has notes, starts and ends quantized
(by default to the nearer of the sixteenth grid and the eighth-triplet grid; or a fixed grid such as "1/16"), notes starting and ending
together merged into chords, measures from the file's time signatures, keys and tempos from its meta events, lyric
events attached to the note they start with.
"""

from __future__ import annotations

import bisect
import math
from fractions import Fraction

from engine.formats.midi import smf
from engine.formats.notation.model import Measure, NotationError, Note, Part, Score, performed

MIN_GRID = Fraction(1, 64)
MAX_MIDI_MEASURES = 20000


# ---------------------------------------------------------------------------
# JSON score -> notation
# ---------------------------------------------------------------------------

def _beats(value: float) -> Fraction:
    return Fraction(value).limit_denominator(96)


def measures_for(end: Fraction, time: tuple[int, int], key: tuple[int, bool] | None,
                 tempos: list[tuple[Fraction, float]]) -> list[Measure]:
    length = Fraction(time[0] * 4, time[1])
    count = max(1, math.ceil(end / length)) if end > 0 else 1
    if count > MAX_MIDI_MEASURES:             # a note at beat 1e8 asked for 25M measures (review 2026-10-29)
        raise NotationError(f"the score is too long ({count:,} measures, limit {MAX_MIDI_MEASURES:,})")
    measures = [Measure(str(i + 1), length * i, length, time, key) for i in range(count)]
    for beat, bpm in tempos:
        index = min(count - 1, int(beat // length))
        measures[index].tempos.append((beat - measures[index].start, bpm))
    return measures


def from_json(raw, max_notes: int = 20000, max_seconds: float = 600.0) -> Score:
    """create_midi's JSON score -> a notation Score (ScoreError from engine.formats.midi.score when it is not valid)."""
    from engine.formats.midi.score import ScoreError, parse_score
    from engine.formats.midi.theory import program_name
    from engine.formats.notation.layout import CLEFS
    from engine.formats.notation.lyrics import MAX_VERSES, assign_verse

    parsed = parse_score(raw, max_notes, max_seconds)
    tempos = [(_beats(beat), bpm) for beat, bpm in parsed.tempos]
    score = Score(parsed.title, str(raw.get("composer") or "").strip()[:120], "JSON")
    tracks_raw = [t for t in raw.get("tracks") or [] if isinstance(t, dict)]
    bar = Fraction(parsed.time_signature[0] * 4, parsed.time_signature[1])
    errors: list[str] = []
    end = Fraction(0)
    shared: dict[str, Part] = {}
    for number, track in enumerate(parsed.tracks):
        chords: dict[tuple[Fraction, Fraction], set[int]] = {}
        velocity: dict[tuple[Fraction, Fraction], int] = {}
        for note in track.notes:
            span = (_beats(note.start), _beats(note.duration))
            chords.setdefault(span, set()).add(note.pitch)
            velocity[span] = max(velocity.get(span, 0), note.velocity)
        notes = [Note(start, duration, tuple(sorted(pitches)), velocity=velocity[(start, duration)])
                 for (start, duration), pitches in sorted(chords.items())]
        track_raw = tracks_raw[number] if number < len(tracks_raw) else {}
        lyrics = track_raw.get("lyrics")
        verses = [lyrics] if isinstance(lyrics, str) else lyrics.get("verses") if isinstance(lyrics, dict) else lyrics
        if isinstance(verses, list):
            for verse_number, text in enumerate([v for v in verses if isinstance(v, str)][:MAX_VERSES], 1):
                if text.strip():
                    assign_verse(notes, verse_number, text)
        end = max([end] + [n.end for n in notes])
        clef = str(track_raw.get("clef") or "").strip().lower().replace("-", "_").replace("treble8", "treble_8")
        if clef and clef not in CLEFS:
            errors.append(f"track '{track.name}': clef '{clef}' unknown (use {', '.join(sorted(CLEFS))})")
            clef = ""
        part_chords = _chord_symbols(track_raw.get("chord_symbols"), bar, f"track '{track.name}'", errors)
        staff = str(track_raw.get("staff") or "").strip()[:80]
        if staff and staff in shared:
            # another voice on a staff an earlier track opened
            part = shared[staff]
            voice = _voice_number(track_raw.get("voice"), max(n.voice for n in part.notes) + 1 if part.notes else 2)
            for note in notes:
                note.voice = voice
            part.notes = sorted(part.notes + notes, key=lambda n: (n.start, n.voice))
            part.voice_names[voice] = track.name
            part.chords = sorted(part.chords + part_chords, key=lambda c: c.start)
            part.clef = part.clef if clef == part.clef else ""     # voices of different clefs: by range
            continue
        voice = _voice_number(track_raw.get("voice"), 1)
        for note in notes:
            note.voice = voice
        part = Part(staff or track.name, track.program, track.drums, notes,
                    instrument="Drums" if track.drums else program_name(track.program), clef=clef, chords=part_chords)
        if staff:
            part.voice_names[voice] = track.name
            shared[staff] = part
        score.parts.append(part)
    if score.parts:
        top = _chord_symbols(raw.get("chord_symbols"), bar, "chord_symbols", errors)
        score.parts[0].chords = sorted(score.parts[0].chords + top, key=lambda c: c.start)
        end = max([end] + [c.start for p in score.parts for c in p.chords])
    if errors:
        raise ScoreError(errors)
    try:
        score.measures = measures_for(end, parsed.time_signature, parsed.key, tempos)
    except NotationError as exc:              # a chord symbol far away (review 2026-10-29)
        raise ScoreError([str(exc)]) from exc
    layout = str(raw.get("layout") or "").strip()
    if layout or raw.get("piano_reduction"):
        from engine.formats.notation.choir import choir_layout

        try:
            score = choir_layout(score, layout or "satb-4", bool(raw.get("piano_reduction")))
        except NotationError as exc:
            raise ScoreError([str(exc)]) from exc
    return score


def _voice_number(value, default: int) -> int:
    try:
        number = int(value) if value not in (None, "") else default
    except (TypeError, ValueError):
        number = default
    return max(1, min(4, number))


MAX_CHORD_SYMBOLS = 5000


def _chord_symbols(raw, bar: Fraction, label: str, errors: list[str]) -> list:
    """Chord symbols from [[beat, "Am"], {"beat": 4, "chord": "F"}] or a string of bars "C | G | Am F"."""
    from engine.formats.notation.model import ChordSymbol

    if raw in (None, "", []):
        return []
    out: list[ChordSymbol] = []
    if isinstance(raw, str):
        bars = [b.split() for b in raw.replace("\n", "|").strip().strip("|").split("|")]
        for index, symbols in enumerate(bars):
            for position, symbol in enumerate(symbols):
                if symbol not in ("%", "/", "-"):
                    out.append(ChordSymbol(bar * index + bar * Fraction(position, len(symbols)), symbol[:40]))
        return out[:MAX_CHORD_SYMBOLS]
    if not isinstance(raw, list):
        errors.append(f"{label}: chord_symbols must be a list of [beat, chord] or a string of bars \"C | G | Am F\"")
        return []
    for item in raw[:MAX_CHORD_SYMBOLS]:
        beat, text = None, None
        if isinstance(item, (list, tuple)) and len(item) == 2:
            beat, text = item
        elif isinstance(item, dict):
            beat, text = item.get("beat", item.get("start")), item.get("chord", item.get("symbol"))
        try:
            value = _beats(float(beat))
        except (TypeError, ValueError):
            value = None
        if value is None or value < 0 or not isinstance(text, str) or not text.strip():
            errors.append(f"{label}: chord symbol {item!r} is not [beat, \"chord\"]")
            continue
        out.append(ChordSymbol(value, text.strip()[:40]))
    return out


# ---------------------------------------------------------------------------
# Notation -> MIDI
# ---------------------------------------------------------------------------

def _channels(parts: list[Part], warnings: list[str]) -> list[int]:
    channels: list[int] = []
    free = [c for c in range(16) if c != 9]
    by_program: dict[int, int] = {}
    for part in parts:
        if part.drums:
            channels.append(9)
            continue
        if free:
            channel = free.pop(0)
            by_program.setdefault(part.program, channel)
        else:
            melodic = [c for c in range(16) if c != 9]
            channel = by_program.get(part.program, melodic[len(channels) % len(melodic)])
            warnings.append(f"more than 15 instrument parts: '{part.name}' shares MIDI channel {channel + 1}")
        channels.append(channel)
    return channels


def to_midi(score: Score, expand_repeats: bool = True) -> smf.MidiFile:
    from engine.formats.midi.score import Score as MidiScore
    from engine.formats.midi.score import ScoreNote, ScoreTrack, score_to_midi

    played_parts, played_measures = performed(score, expand_repeats)
    channels = _channels(score.parts, score.warnings)
    tracks: list[ScoreTrack] = []
    lyrics: list[list[tuple[Fraction, str]]] = []
    for part, notes, channel in zip(score.parts, played_parts, channels):
        cut: dict[int, PlayedRef] = {}
        out: list[ScoreNote] = []
        part_lyrics: list[tuple[Fraction, str]] = []
        for note in notes:
            previous = cut.get(note.pitch)
            if previous is not None and previous.end > note.start:
                previous.note.duration = float(note.start - previous.start)       # same pitch overlapping: cut
            if note.duration <= 0:
                continue
            made = ScoreNote(note.pitch, float(note.start), float(note.duration), max(1, min(127, note.velocity)))
            out.append(made)
            cut[note.pitch] = PlayedRef(made, note.start, note.start + note.duration)
            if note.lyric:
                part_lyrics.append((note.start, note.lyric))
        out = [n for n in out if n.duration > 1e-9]
        tracks.append(ScoreTrack(part.name[:80] or "Part", part.program, part.drums, channel, out))
        lyrics.append(part_lyrics)
    tempos: list[tuple[float, float]] = []
    for start, measure in played_measures:
        for offset, bpm in measure.tempos:
            tempos.append((float(start + offset), bpm))
    tempo_map: dict[float, float] = {}
    for beat, bpm in tempos:
        tempo_map[beat] = bpm
    current = None
    for beat in sorted(tempo_map):
        if tempo_map[beat] == current and beat:
            del tempo_map[beat]             # the same tempo again (a repeat played twice): no new event
        else:
            current = tempo_map[beat]
    if 0.0 not in tempo_map:
        tempo_map[0.0] = min(tempo_map.items())[1] if tempo_map else 120.0
    first = score.measures[0] if score.measures else Measure("1")
    midi_score = MidiScore(score.title, sorted(tempo_map.items()), first.time, first.key, tracks)
    midi = score_to_midi(midi_score)
    conductor = midi.tracks[0]
    extra: list[smf.Event] = []
    previous_time, previous_key = first.time, first.key
    for start, measure in played_measures[1:]:
        tick = int(round(start * 480))
        if measure.time != previous_time:
            extra.append(smf.meta_time_signature(tick, *measure.time))
            previous_time = measure.time
        if measure.key is not None and measure.key != previous_key:
            extra.append(smf.meta_key_signature(tick, *measure.key))
            previous_key = measure.key
    if score.composer:
        extra.append(smf.meta_text(0, smf.META_COPYRIGHT, score.composer))
    _insert(conductor, extra)
    for track, part_lyrics in zip(midi.tracks[1:], lyrics):
        _insert(track, [smf.meta_text(int(round(beat * 480)), smf.META_LYRIC, text) for beat, text in part_lyrics])
    return midi


class PlayedRef:
    __slots__ = ("note", "start", "end")

    def __init__(self, note, start: Fraction, end: Fraction):
        self.note, self.start, self.end = note, start, end


def _insert(track: smf.Track, events: list[smf.Event]) -> None:
    if not events:
        return
    body = [e for e in track.events if not (e.type == "meta" and e.meta_type == smf.META_END_OF_TRACK)]
    end = max([e.tick for e in track.events] + [e.tick for e in events])
    body += events
    body.sort(key=lambda e: e.tick)                 # stable: what was there first stays first at a tick
    body.append(smf.Event(end, "meta", meta_type=smf.META_END_OF_TRACK))
    track.events = body


# ---------------------------------------------------------------------------
# MIDI -> notation
# ---------------------------------------------------------------------------

AUTO = None                                 # the adaptive grid: sixteenths or eighth-note triplets, per time value
BINARY_GRID, TRIPLET_GRID = Fraction(1, 4), Fraction(1, 3)
TRIPLET_MARGIN = Fraction(1, 24)            # a triplet position wins only when it is clearly closer


def parse_grid(text) -> Fraction | None:
    """
    A quantization grid in quarter-note beats from a note value: "1/16" (a sixteenth = 1/4 beat), "1/8", "1/32",
    "1/24" (sixteenth triplets)... "auto" or "" = None: each time value goes to the nearer of the sixteenth grid
    and the eighth-triplet grid (the triplet one only when it is clearly closer).
    """
    if text in (None, "") or str(text).strip().lower() == "auto":
        return AUTO
    try:
        value = Fraction(str(text).strip())
    except (ValueError, ZeroDivisionError) as exc:
        raise NotationError(f"quantize '{text}' is not a note value like 1/16") from exc
    if value <= 0:
        raise NotationError(f"quantize '{text}' must be positive")
    grid = value * 4 if value <= 1 else Fraction(4, value)     # "1/16" = a sixteenth = 1/4 beat; "16" the same
    return max(MIN_GRID, min(Fraction(4), grid))


def quantize(value: Fraction, grid: Fraction | None) -> Fraction:
    if grid is not None:
        return Fraction(round(value / grid)) * grid
    binary = Fraction(round(value / BINARY_GRID)) * BINARY_GRID
    triplet = Fraction(round(value / TRIPLET_GRID)) * TRIPLET_GRID
    return triplet if abs(triplet - value) + TRIPLET_MARGIN < abs(binary - value) else binary


def from_midi(midi: smf.MidiFile, grid: Fraction | None = AUTO, title: str = "") -> Score:
    from engine.formats.midi.analysis import analyse
    from engine.formats.midi.theory import program_name

    result = analyse(midi)
    timing = result.timing
    division = timing.division

    def beat(tick: int) -> Fraction:
        return quantize(Fraction(tick, division), grid)

    smallest = grid if grid is not None else BINARY_GRID

    groups: dict[tuple[int, int], list] = {}
    for note in result.notes:
        groups.setdefault((note.track, note.channel), []).append(note)
    lyric_by_track: dict[int, dict[Fraction, str]] = {}
    for number, track in enumerate(midi.tracks):
        for event in track.events:
            if event.type == "meta" and event.meta_type == smf.META_LYRIC:
                text = event.text().strip()
                if text and text not in ("\r", "\n"):
                    lyric_by_track.setdefault(number, {}).setdefault(beat(event.tick), text)
    score = Score(title or _midi_title(midi), "", "MIDI")
    end = Fraction(0)
    for (track_number, channel), notes in sorted(groups.items()):
        chords: dict[tuple[Fraction, Fraction], set[int]] = {}
        velocity: dict[tuple[Fraction, Fraction], int] = {}
        for note in notes:
            start = beat(note.start)
            stop = beat(note.end)
            if stop > start:
                duration = stop - start
            else:                           # shorter than the grid: one grid step (a triplet step on a triplet onset)
                duration = TRIPLET_GRID if grid is None and start.denominator % 3 == 0 else smallest
            chords.setdefault((start, duration), set()).add(note.pitch)
            velocity[(start, duration)] = max(velocity.get((start, duration), 0), note.velocity)
        part_notes = [Note(start, duration, tuple(sorted(pitches)), velocity=velocity[(start, duration)])
                      for (start, duration), pitches in sorted(chords.items())]
        words = lyric_by_track.get(track_number, {})
        used: set[Fraction] = set()
        for note in part_notes:
            if note.start in words and note.start not in used:
                note.lyric = words[note.start]
                used.add(note.start)
        end = max([end] + [n.end for n in part_notes])
        drums = channel == 9
        program = notes[0].program
        name = midi.tracks[track_number].name or ("Drums" if drums else program_name(program))
        if sum(1 for key in groups if key[0] == track_number) > 1:
            name = f"{name} (channel {channel + 1})"
        score.parts.append(Part(name, program, drums, part_notes, "Drums" if drums else program_name(program)))
    if not score.parts:
        raise NotationError("the MIDI file has no notes")
    score.measures = _midi_measures(timing, end, beat)
    return score


def _midi_title(midi: smf.MidiFile) -> str:
    return midi.tracks[0].name if midi.tracks and midi.format == 1 else ""


def _midi_measures(timing, end: Fraction, beat) -> list[Measure]:
    signatures = [(beat(tick), signature) for tick, signature in timing.signatures]
    keys = [(beat(tick), key) for tick, key in timing.keys]
    tempos = [(beat(tick), round(timing.bpm(tempo), 3)) for tick, tempo in timing.tempos]
    measures: list[Measure] = []
    position = Fraction(0)
    index = 0
    while (position < end or not measures) and len(measures) < MAX_MIDI_MEASURES:
        while index + 1 < len(signatures) and signatures[index + 1][0] <= position:
            index += 1
        time = signatures[index][1]
        length = Fraction(time[0] * 4, time[1])
        if index + 1 < len(signatures) and position < signatures[index + 1][0] < position + length:
            length = signatures[index + 1][0] - position          # a change mid-bar starts a new bar
        measures.append(Measure(str(len(measures) + 1), position, length, time))
        position += length
    starts = [m.start for m in measures]
    current = None
    keys.sort(key=lambda item: item[0])                  # stable: at one beat the last key event wins, as before
    next_key = 0
    for measure in measures:                             # one walk over the keys (not a scan per measure)
        while next_key < len(keys) and keys[next_key][0] <= measure.start:
            current = keys[next_key][1]
            next_key += 1
        measure.key = current
    for at, bpm in tempos:
        target = measures[max(0, bisect.bisect_right(starts, at) - 1)]
        offset = at - target.start
        target.tempos = [t for t in target.tempos if t[0] != offset] + [(offset, bpm)]
    return measures
