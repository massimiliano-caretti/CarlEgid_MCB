"""
The JSON score of the create_midi tool -> a format 1 MidiFile (480 ticks per quarter note).

    {"title": "...", "tempo": 120 | [{"beat": 0, "bpm": 120}, {"bar": 9, "bpm": 90}],
     "time_signature": "4/4", "key": "A minor",
     "patterns": {"groove": [note items...]},                      # optional, reusable blocks
     "tracks": [{"name": "Piano", "instrument": "piano" | 0-127 | "drums", "channel": 1-16 (optional),
                 "velocity": 90,
                 "notes": [{"pitch": "C4" | 60 | ["C4", "E4", "G4"], "start": 0, "duration": 1, "velocity": 100},
                           {"chord": "Am7", "octave": 3, "start": 4, "duration": 4},
                           {"pattern": "groove", "start": 8, "repeat": 4}],
                 "sequence": "C4:1 D4:0.5 E4:0.5 r:1 C4+E4+G4:2",   # optional: notes one after the other
                 "repeat": 2}],                                     # optional: the whole track again
     "length_s": 210}                                               # optional: every track loops to this length

"length_s" (also "duration_s") fills a requested duration: each track's material (rounded up to whole bars) is
played again and again until that many seconds, the last copy cut at the end; a track already longer is cut there.

Beats are quarter notes (start and duration), from 0. A sequence token is PITCH[:DURATION] ("r" = rest,
"C4+E4+G4" = chord, the duration defaults to the previous one; drum names use underscores: open_hihat).
A pattern copy lasts the pattern's "length" in beats, or its notes rounded up to whole bars; "every" overrides it.
Drums: instrument "drums" or channel 10, pitches are drum names (kick, snare, hihat...) or note numbers.

Validation collects readable errors (pitch range, unknown names, negative or zero durations, same-pitch notes that
overlap on a channel, too many notes, a score longer than the limit) and raises ScoreError with all of them.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field

from engine.formats.midi import smf
from engine.formats.midi.theory import (
    DRUM_CHANNEL, parse_chord, parse_drum, parse_key, parse_note, program_name, resolve_instrument,
)

TICKS = 480
MAX_TRACKS = 16
MAX_REPEAT = 256
MAX_ERRORS = 12
EPSILON = 1e-6


class ScoreError(ValueError):
    def __init__(self, errors: list[str]):
        self.errors = errors
        shown = errors[:MAX_ERRORS]
        more = f"\n(and {len(errors) - MAX_ERRORS} more)" if len(errors) > MAX_ERRORS else ""
        super().__init__("\n".join(f"- {e}" for e in shown) + more)


@dataclass
class ScoreNote:
    pitch: int
    start: float            # beats (quarter notes)
    duration: float
    velocity: int


@dataclass
class ScoreTrack:
    name: str
    program: int
    drums: bool
    channel: int
    notes: list[ScoreNote] = field(default_factory=list)


@dataclass
class Score:
    title: str
    tempos: list[tuple[float, float]]           # (beat, bpm)
    time_signature: tuple[int, int]
    key: tuple[int, bool] | None
    tracks: list[ScoreTrack]

    @property
    def end_beat(self) -> float:
        return max((n.start + n.duration for t in self.tracks for n in t.notes), default=0.0)

    def seconds_at(self, beat: float) -> float:
        total, previous_beat, previous_bpm = 0.0, 0.0, self.tempos[0][1]
        for change_beat, bpm in self.tempos[1:]:
            if change_beat >= beat:
                break
            total += (change_beat - previous_beat) * 60 / previous_bpm
            previous_beat, previous_bpm = change_beat, bpm
        return total + (beat - previous_beat) * 60 / previous_bpm

    @property
    def note_count(self) -> int:
        return sum(len(t.notes) for t in self.tracks)


def _number(value, what: str, errors: list[str], minimum: float | None = None, default: float | None = None) -> float | None:
    if value is None or value == "":
        if default is None:
            errors.append(f"{what} is missing")
        return default
    try:
        if isinstance(value, str) and "/" in value:
            top, bottom = value.split("/", 1)
            number = float(top) / float(bottom)
        else:
            number = float(value)
    except (TypeError, ValueError, ZeroDivisionError):
        errors.append(f"{what} '{value}' is not a number")
        return default
    if not math.isfinite(number) or (minimum is not None and number < minimum):
        errors.append(f"{what} {value} is out of range" + (f" (at least {minimum:g})" if minimum is not None else ""))
        return default
    return number


def _time_signature(value, errors: list[str]) -> tuple[int, int]:
    if value in (None, ""):
        return 4, 4
    try:
        if isinstance(value, str):
            top, bottom = (int(part) for part in value.replace(" ", "").split("/"))
        else:
            top, bottom = (int(part) for part in value)
    except (TypeError, ValueError):
        errors.append(f"time_signature '{value}' is not valid (use e.g. \"4/4\", \"3/4\", \"6/8\")")
        return 4, 4
    if not 1 <= top <= 32 or bottom not in (1, 2, 4, 8, 16, 32):
        errors.append(f"time_signature {top}/{bottom} is not valid (numerator 1-32, denominator 1, 2, 4, 8, 16 or 32)")
        return 4, 4
    return top, bottom


def _tempos(value, bar_beats: float, errors: list[str]) -> list[tuple[float, float]]:
    if value in (None, ""):
        return [(0.0, 120.0)]
    items = value if isinstance(value, list) else [{"beat": 0, "bpm": value}]
    tempos: dict[float, float] = {}
    for index, item in enumerate(items):
        if not isinstance(item, dict):
            item = {"beat": 0 if index == 0 else None, "bpm": item}
        bpm = _number(item.get("bpm"), f"tempo {index + 1} bpm", errors, default=120.0)
        if not 20 <= bpm <= 400:
            errors.append(f"tempo {bpm:g} bpm is out of range (20-400)")
            bpm = 120.0
        if item.get("bar") is not None:
            bar = _number(item.get("bar"), f"tempo {index + 1} bar", errors, minimum=1, default=1)
            beat = (bar - 1) * bar_beats
        else:
            beat = _number(item.get("beat"), f"tempo {index + 1} beat", errors, minimum=0, default=0.0)
        tempos[beat] = bpm
    if 0.0 not in tempos:
        tempos[0.0] = min(tempos.items())[1]
    return sorted(tempos.items())


def _parse_sequence(text: str, drums: bool, start: float, velocity: int, label: str, errors: list[str]) -> list[dict]:
    items, position, duration = [], start, 1.0
    for token in re.split(r"[\s,;|]+", str(text).strip()):
        if not token:
            continue
        name, _, length = token.partition(":")
        if length:
            value = _number(length, f"{label}: duration of '{token}'", errors, default=None)
            if value is None or value <= 0:
                if value is not None:
                    errors.append(f"{label}: duration of '{token}' must be positive")
                continue
            duration = value
        if name.lower() not in ("r", "rest", "-", "_", "."):
            pitches = [p.replace("_", " ") if drums else p for p in name.split("+") if p]
            items.append({"pitch": pitches if len(pitches) > 1 else (pitches[0] if pitches else name),
                          "start": position, "duration": duration, "velocity": velocity})
        position += duration
    return items


def _pitches(item: dict, drums: bool, label: str, errors: list[str]) -> list[int]:
    if item.get("chord") not in (None, ""):
        octave = item.get("octave", 3 if not drums else 4)
        try:
            return parse_chord(str(item["chord"]), int(octave))
        except (TypeError, ValueError) as exc:
            errors.append(f"{label}: {exc}")
            return []
    raw = item.get("pitch", item.get("note", item.get("pitches")))
    if raw is None or raw == "" or raw == []:
        errors.append(f"{label}: no pitch (give \"pitch\": \"C4\", a list of pitches, or \"chord\": \"Am\")")
        return []
    values = raw if isinstance(raw, list) else [raw]
    pitches = []
    for value in values:
        try:
            pitches.append(parse_drum(value) if drums else parse_note(value))
        except ValueError as exc:
            errors.append(f"{label}: {exc}")
    return pitches


def _pattern_length(notes: list[ScoreNote], bar_beats: float) -> float:
    end = max((n.start + n.duration for n in notes), default=0.0)
    return max(bar_beats, math.ceil(end / bar_beats - EPSILON) * bar_beats)


class _Builder:
    def __init__(self, raw: dict, bar_beats: float, max_notes: int, errors: list[str]):
        self.patterns = raw.get("patterns") if isinstance(raw.get("patterns"), dict) else {}
        self.bar_beats = bar_beats
        self.max_notes = max_notes
        self.errors = errors
        self.count = 0

    def notes(self, items, drums: bool, velocity: int, label: str, depth: int = 0) -> list[ScoreNote]:
        if not isinstance(items, list):
            self.errors.append(f"{label}: notes must be a list")
            return []
        out: list[ScoreNote] = []
        for index, item in enumerate(items):
            where = f"{label} note {index + 1}"
            if not isinstance(item, dict):
                self.errors.append(f"{where}: must be an object like {{\"pitch\": \"C4\", \"start\": 0, \"duration\": 1}}")
                continue
            if item.get("pattern") not in (None, ""):
                out += self.pattern(item, drums, velocity, where, depth)
            else:
                out += self.single(item, drums, velocity, where)
            if self.count > self.max_notes:
                return out
        return out

    def single(self, item: dict, drums: bool, velocity: int, where: str) -> list[ScoreNote]:
        start = _number(item.get("start", item.get("beat")), f"{where} start", self.errors, minimum=0, default=0.0)
        duration = _number(item.get("duration", item.get("length")), f"{where} duration", self.errors,
                           default=0.25 if drums else 1.0)
        if duration is not None and duration <= 0:
            self.errors.append(f"{where}: duration {duration:g} must be greater than 0")
            return []
        level = int(_number(item.get("velocity"), f"{where} velocity", self.errors, default=velocity) or velocity)
        if not 1 <= level <= 127:
            self.errors.append(f"{where}: velocity {level} out of range 1-127")
            level = max(1, min(127, level))
        made = [ScoreNote(p, start, duration, level) for p in _pitches(item, drums, where, self.errors)]
        self.count += len(made)
        return made

    def pattern(self, item: dict, drums: bool, velocity: int, where: str, depth: int) -> list[ScoreNote]:
        name = str(item["pattern"])
        if depth > 4:
            self.errors.append(f"{where}: patterns nested too deeply")
            return []
        body = self.patterns.get(name)
        if body is None:
            self.errors.append(f"{where}: unknown pattern '{name}' (defined: {', '.join(self.patterns) or 'none'})")
            return []
        declared_length = None
        if isinstance(body, dict):
            declared_length = body.get("length")
            if body.get("sequence"):
                body = _parse_sequence(body["sequence"], drums, 0.0, velocity, f"pattern '{name}'", self.errors)
            else:
                body = body.get("notes", [])
        if isinstance(body, str):
            body = _parse_sequence(body, drums, 0.0, velocity, f"pattern '{name}'", self.errors)
        base = self.notes(body, drums, velocity, f"pattern '{name}'", depth + 1)
        length = _number(item.get("every", declared_length), f"{where} every", self.errors, default=None) \
            if item.get("every", declared_length) is not None else _pattern_length(base, self.bar_beats)
        if not length or length <= 0:
            length = _pattern_length(base, self.bar_beats)
        start = _number(item.get("start", 0), f"{where} start", self.errors, minimum=0, default=0.0)
        repeat = int(_number(item.get("repeat", 1), f"{where} repeat", self.errors, minimum=1, default=1))
        if repeat > MAX_REPEAT:
            self.errors.append(f"{where}: repeat {repeat} is too large (at most {MAX_REPEAT})")
            repeat = 1
        transpose = int(_number(item.get("transpose", 0), f"{where} transpose", self.errors, default=0))
        out = []
        for copy in range(repeat):
            if self.count + len(out) - len(base) > self.max_notes:
                break                                    # over the limit: the caller reports it (never built in full)
            for note in base:
                pitch = note.pitch + (0 if drums else transpose)
                if not 0 <= pitch <= 127:
                    self.errors.append(f"{where}: transposed note {pitch} out of range 0-127")
                    self.count += len(out) - len(base)
                    return out
                out.append(ScoreNote(pitch, start + copy * length + note.start, note.duration, note.velocity))
        self.count += len(out) - len(base)
        return out


def parse_score(raw, max_notes: int = 20000, max_seconds: float = 600.0) -> Score:
    """The JSON score -> a validated Score; ScoreError listing every problem found."""
    errors: list[str] = []
    if not isinstance(raw, dict):
        raise ScoreError(["the score must be an object with \"tracks\""])
    signature = _time_signature(raw.get("time_signature", raw.get("meter")), errors)
    bar_beats = signature[0] * 4 / signature[1]
    tempos = _tempos(raw.get("tempo", raw.get("bpm")), bar_beats, errors)
    key = None
    if raw.get("key"):
        try:
            key = parse_key(raw["key"])
        except ValueError as exc:
            errors.append(str(exc))
    tracks_raw = raw.get("tracks")
    if not isinstance(tracks_raw, list) or not tracks_raw:
        raise ScoreError(errors + ["\"tracks\" must be a non-empty list of tracks"])
    if len(tracks_raw) > MAX_TRACKS:
        errors.append(f"too many tracks ({len(tracks_raw)}, at most {MAX_TRACKS}: 15 instruments + drums)")
        tracks_raw = tracks_raw[:MAX_TRACKS]
    builder = _Builder(raw, bar_beats, max_notes, errors)
    tracks: list[ScoreTrack] = []
    used_channels: dict[int, tuple[str, int, bool]] = {}
    for index, track_raw in enumerate(tracks_raw):
        if not isinstance(track_raw, dict):
            errors.append(f"track {index + 1} must be an object")
            continue
        name = str(track_raw.get("name") or f"Track {index + 1}")[:80]
        label = f"track '{name}'"
        try:
            program, drums = resolve_instrument(track_raw.get("instrument", track_raw.get("program")))
        except ValueError as exc:
            errors.append(f"{label}: {exc}")
            program, drums = 0, False
        channel = None
        if track_raw.get("channel") not in (None, ""):
            number = _number(track_raw.get("channel"), f"{label} channel", errors, default=None)
            if number is not None and (number != int(number) or not 1 <= number <= 16):
                errors.append(f"{label}: channel {track_raw['channel']} out of range 1-16 (10 = drums)")
            elif number is not None:
                channel = int(number) - 1
                drums = drums or channel == DRUM_CHANNEL
        if drums:
            channel = DRUM_CHANNEL
        velocity = int(_number(track_raw.get("velocity"), f"{label} velocity", errors, default=90) or 90)
        velocity = max(1, min(127, velocity))
        notes = builder.notes(track_raw.get("notes") or [], drums, velocity, label)
        if track_raw.get("sequence"):
            start = _number(track_raw.get("sequence_start", 0), f"{label} sequence_start", errors, minimum=0, default=0.0)
            notes += builder.notes(_parse_sequence(track_raw["sequence"], drums, start, velocity, label, errors),
                                   drums, velocity, f"{label} sequence")
        repeat = int(_number(track_raw.get("repeat", 1), f"{label} repeat", errors, minimum=1, default=1))
        if repeat > 1:
            if repeat > MAX_REPEAT:
                errors.append(f"{label}: repeat {repeat} is too large (at most {MAX_REPEAT})")
                repeat = 1
            every = _number(track_raw.get("every"), f"{label} every", errors, default=None) \
                if track_raw.get("every") is not None else _pattern_length(notes, bar_beats)
            every = every if every and every > 0 else _pattern_length(notes, bar_beats)
            base = list(notes)
            builder.count += len(base) * (repeat - 1)
            if builder.count > max_notes:                # checked before the copies are made
                raise ScoreError(errors + [f"too many notes (more than {max_notes:,}): shorten the score"])
            notes = [ScoreNote(n.pitch, n.start + copy * every, n.duration, n.velocity)
                     for copy in range(repeat) for n in base]
        if builder.count > max_notes:
            raise ScoreError(errors + [f"too many notes (more than {max_notes:,}): shorten the score"])
        if channel is None:
            channel = next((c for c in range(16) if c != DRUM_CHANNEL and c not in used_channels), None)
            if channel is None:
                errors.append(f"{label}: no free MIDI channel left (15 instruments + drums at most)")
                continue
        previous = used_channels.get(channel)
        if previous and not drums and previous[1] != program:
            errors.append(f"{label} and track '{previous[0]}' both use channel {channel + 1} with different "
                          "instruments: give one of them another channel (or none, to get a free one)")
        used_channels.setdefault(channel, (name, program, drums))
        tracks.append(ScoreTrack(name, program, drums, channel, notes))
    if not any(t.notes for t in tracks) and not errors:
        errors.append("the score has no notes")
    length = raw.get("length_s", raw.get("duration_s"))
    if length not in (None, "") and not errors:
        seconds = _number(length, "length_s", errors, minimum=1, default=None)
        if seconds is not None and seconds > max_seconds:
            errors.append(f"length_s {seconds:g} is more than the limit of {max_seconds:.0f} s (midi.max_seconds)")
        elif seconds is not None:
            timing = Score("", tempos, signature, key, [])
            builder.count = _loop_to(tracks, _beat_at(timing, seconds), bar_beats, max_notes)
            if builder.count > max_notes:
                raise ScoreError(errors + [f"too many notes (more than {max_notes:,}) at length_s {seconds:g}: "
                                           "use fewer notes per bar or a shorter length"])
    _check_overlaps(tracks, errors)
    score = Score(str(raw.get("title") or raw.get("name") or "").strip()[:120], tempos, signature, key, tracks)
    if not errors:
        seconds = score.seconds_at(score.end_beat)
        if seconds > max_seconds:
            errors.append(f"the score lasts {seconds:.0f} s, more than the limit of {max_seconds:.0f} s (midi.max_seconds)")
    if errors:
        raise ScoreError(errors)
    return score


def _beat_at(score: Score, seconds: float) -> float:
    """The beat reached after `seconds` (the inverse of Score.seconds_at, tempo changes included)."""
    low, high = 0.0, 1.0
    while score.seconds_at(high) < seconds:
        high *= 2
    for _ in range(60):
        middle = (low + high) / 2
        low, high = (middle, high) if score.seconds_at(middle) < seconds else (low, middle)
    return high


def _loop_to(tracks: list[ScoreTrack], end: float, bar_beats: float, max_notes: int | None = None) -> int:
    """
    Every track's notes repeated (whole bars) up to beat `end`, the notes past it cut; the new note count. With
    max_notes, the looping stops as soon as the count passes it (the caller refuses the score).
    """
    count = 0
    for track in tracks:
        if not track.notes:
            continue
        period = _pattern_length(track.notes, bar_beats)
        base = sorted(track.notes, key=lambda n: n.start)
        looped: list[ScoreNote] = []
        copy = 0
        while copy * period < end - EPSILON:
            if max_notes is not None and count + len(looped) > max_notes:
                break
            for note in base:
                start = note.start + copy * period
                if start >= end - EPSILON:
                    break
                looped.append(ScoreNote(note.pitch, start, min(note.duration, end - start), note.velocity))
            copy += 1
        track.notes[:] = looped
        count += len(looped)
    return count


def _check_overlaps(tracks: list[ScoreTrack], errors: list[str]) -> None:
    """Two notes of the same pitch on the same channel may not overlap (a MIDI note-off would cut both)."""
    by_key: dict[tuple[int, int], list[tuple[float, float, str]]] = {}
    for track in tracks:
        for note in track.notes:
            by_key.setdefault((track.channel, note.pitch), []).append((note.start, note.start + note.duration, track.name))
    reported = 0
    for (channel, pitch), spans in sorted(by_key.items()):
        spans.sort()
        for (start, end, name), (next_start, _, next_name) in zip(spans, spans[1:]):
            if next_start < end - EPSILON:
                from engine.formats.midi.theory import drum_name, note_name

                label = drum_name(pitch) if channel == DRUM_CHANNEL else note_name(pitch)
                where = f"track '{name}'" + (f" and track '{next_name}'" if next_name != name else "")
                errors.append(f"{where}: two {label} notes overlap (one from beat {start:g} to {end:g}, the next starts "
                              f"at beat {next_start:g}); shorten the first or remove the duplicate")
                reported += 1
                if reported >= MAX_ERRORS:
                    return
                break


def score_to_midi(score: Score) -> smf.MidiFile:
    def tick(beat: float) -> int:
        return int(round(beat * TICKS))

    conductor = smf.Track()
    if score.title:
        conductor.events.append(smf.meta_text(0, smf.META_TRACK_NAME, score.title))
    conductor.events.append(smf.meta_time_signature(0, *score.time_signature))
    if score.key:
        conductor.events.append(smf.meta_key_signature(0, *score.key))
    for beat, bpm in score.tempos:
        conductor.events.append(smf.meta_tempo(tick(beat), bpm))
    end = tick(score.end_beat)
    conductor.events.sort(key=lambda e: e.tick)
    conductor.events.append(smf.Event(max(end, conductor.events[-1].tick), "meta", meta_type=smf.META_END_OF_TRACK))
    midi = smf.MidiFile(format=1, division=TICKS, tracks=[conductor])
    for track in score.tracks:
        out = smf.Track([smf.meta_text(0, smf.META_TRACK_NAME, track.name)])
        if not track.drums:
            out.events.append(smf.meta_text(0, smf.META_INSTRUMENT_NAME, program_name(track.program)))
            out.events.append(smf.Event(0, "program_change", channel=track.channel, data=(track.program,)))
        timed = []
        for note in track.notes:
            start, stop = tick(note.start), tick(note.start + note.duration)
            stop = max(stop, start + 1)
            timed.append((start, 1, smf.Event(start, "note_on", channel=track.channel, data=(note.pitch, note.velocity))))
            timed.append((stop, 0, smf.Event(stop, "note_off", channel=track.channel, data=(note.pitch, 64))))
        timed.sort(key=lambda item: (item[0], item[1]))           # at the same tick: note-offs before note-ons
        out.events += [event for _, _, event in timed]
        out.events.append(smf.Event(max([0] + [t for t, _, _ in timed]), "meta", meta_type=smf.META_END_OF_TRACK))
        midi.tracks.append(out)
    return midi
