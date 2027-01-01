"""
Analysis of a MidiFile: the notes, the timing and the readable description used by inspect_file, summarize_document,
the attachment description and create_midi's own report.

  notes        note-on / note-off paired per (track, channel, pitch) first-in first-out; a note-on with velocity 0 is
               a note-off; a note never closed ends at the end of its track. Each note carries the program of its
               channel at its start (program changes apply to the channel, whatever track they are in).
  tempo map    the tempo events of every track (format 1 keeps them in the first track; format 0/2 inline), sorted:
               tick -> seconds piecewise; SMPTE files have a fixed number of ticks per second.
  bars/beats   from the time-signature events: a position is written bar:beat (both from 1, beats in the unit of
               the signature's denominator, fractional beats as decimals).
The description is bounded: the note listing stops at `max_notes` lines (chords sharing a start are one line).
"""

from __future__ import annotations

import bisect
from collections import Counter, defaultdict, deque
from dataclasses import dataclass

from engine.formats.midi import smf
from engine.formats.midi.theory import (
    DRUM_CHANNEL, drum_name, estimate_key, family_of, key_name, note_name, program_name,
)


@dataclass
class Note:
    track: int
    channel: int
    pitch: int
    start: int              # ticks
    end: int
    velocity: int
    program: int

    @property
    def drums(self) -> bool:
        return self.channel == DRUM_CHANNEL


class Timing:
    """Ticks -> seconds (tempo map) and ticks -> bar:beat (time-signature map) of one file."""

    def __init__(self, midi: smf.MidiFile):
        self.smpte = midi.smpte
        # SMPTE files count ticks per second: their beats are read as quarter notes at 120 bpm
        self.division = max(1, midi.smpte[0] * midi.smpte[1] // 2) if midi.smpte else midi.division
        tempos: dict[int, int] = {}
        signatures: dict[int, tuple[int, int]] = {}
        keys: dict[int, tuple[int, bool]] = {}
        for track in midi.tracks if midi.format != 2 else midi.tracks[:1]:
            for event in track.events:
                if event.type != "meta":
                    continue
                if (tempo := smf.tempo_of(event)) is not None:
                    tempos[event.tick] = tempo
                elif (signature := smf.time_signature_of(event)) is not None:
                    signatures[event.tick] = signature
                elif (key := smf.key_signature_of(event)) is not None:
                    keys.setdefault(event.tick, key)
        if 0 not in tempos:
            tempos[0] = smf.DEFAULT_TEMPO
        self.tempos = sorted(tempos.items())
        self.signatures = sorted(signatures.items()) or [(0, (4, 4))]
        if self.signatures[0][0] != 0:
            self.signatures.insert(0, (0, (4, 4)))
        self.keys = sorted(keys.items())
        # seconds at each tempo change
        self._tempo_ticks = [tick for tick, _ in self.tempos]
        self._tempo_seconds = [0.0]
        for (tick, tempo), (next_tick, _) in zip(self.tempos, self.tempos[1:]):
            self._tempo_seconds.append(self._tempo_seconds[-1] + (next_tick - tick) * tempo / 1e6 / self.division)
        # bar number at each signature change (a change mid-bar starts a new bar, as notation programs do)
        self._sig_ticks = [tick for tick, _ in self.signatures]
        self._sig_bars = [0]
        for (tick, signature), (next_tick, _) in zip(self.signatures, self.signatures[1:]):
            bar_ticks = self.bar_ticks(signature)
            self._sig_bars.append(self._sig_bars[-1] + -(-(next_tick - tick) // bar_ticks))

    def seconds(self, tick: int) -> float:
        if self.smpte:
            frames, ticks = self.smpte
            return tick / (frames * ticks)
        index = bisect.bisect_right(self._tempo_ticks, tick) - 1
        start, tempo = self.tempos[index]
        return self._tempo_seconds[index] + (tick - start) * tempo / 1e6 / self.division

    def beat_ticks(self, signature: tuple[int, int]) -> float:
        return self.division * 4 / signature[1]

    def bar_ticks(self, signature: tuple[int, int]) -> int:
        return max(1, round(self.beat_ticks(signature) * signature[0]))

    def bar_beat(self, tick: int) -> tuple[int, float]:
        """(bar from 1, beat from 1) of a tick (a negative tick counts as 0)."""
        tick = max(0, tick)
        index = bisect.bisect_right(self._sig_ticks, tick) - 1
        start, signature = self.signatures[index]
        offset = tick - start
        bar_ticks = self.bar_ticks(signature)
        bar = self._sig_bars[index] + offset // bar_ticks
        beat = (offset % bar_ticks) / self.beat_ticks(signature)
        return bar + 1, beat + 1

    def position(self, tick: int) -> str:
        bar, beat = self.bar_beat(tick)
        return f"{bar}:{_number(beat)}"

    def bpm(self, tempo: int) -> float:
        return 60_000_000 / tempo


def _number(value: float) -> str:
    rounded = round(value, 3)
    return str(int(rounded)) if rounded == int(rounded) else f"{rounded:g}"


def extract_notes(midi: smf.MidiFile) -> list[Note]:
    """Every note of the file, sorted by start (then track, pitch)."""
    programs: dict[int, list[tuple[int, int]]] = defaultdict(list)      # channel -> [(tick, program)]
    for track in midi.tracks:
        for event in track.events:
            if event.type == "program_change":
                programs[event.channel].append((event.tick, event.data[0]))
    for changes in programs.values():
        changes.sort()

    def program_at(channel: int, tick: int) -> int:
        changes = programs.get(channel)
        if not changes:
            return 0
        index = bisect.bisect_right(changes, (tick, 128)) - 1
        return changes[index][1] if index >= 0 else changes[0][1]

    notes: list[Note] = []
    for number, track in enumerate(midi.tracks):
        open_notes: dict[tuple[int, int], deque[tuple[int, int]]] = defaultdict(deque)
        for event in track.events:
            if event.type == "note_on" and event.data[1] > 0:
                open_notes[(event.channel, event.data[0])].append((event.tick, event.data[1]))
            elif event.type in ("note_off", "note_on"):
                waiting = open_notes.get((event.channel, event.data[0]))
                if waiting:
                    start, velocity = waiting.popleft()          # first in, first out (a list's pop(0) is O(n))
                    notes.append(Note(number, event.channel, event.data[0], start, event.tick, velocity,
                                      program_at(event.channel, start)))
        for (channel, pitch), waiting in open_notes.items():
            for start, velocity in waiting:
                notes.append(Note(number, channel, pitch, start, max(start, track.end_tick), velocity,
                                  program_at(channel, start)))
    notes.sort(key=lambda n: (n.start, n.track, n.pitch))
    return notes


@dataclass
class Analysis:
    midi: smf.MidiFile
    timing: Timing
    notes: list[Note]
    end_tick: int
    duration_s: float


def analyse(midi: smf.MidiFile) -> Analysis:
    timing = Timing(midi)
    notes = extract_notes(midi)
    end_tick = max([t.end_tick for t in midi.tracks] + [n.end for n in notes] + [0])
    return Analysis(midi, timing, notes, end_tick, timing.seconds(end_tick))


def _texts(midi: smf.MidiFile, meta_type: int, limit: int = 40) -> list[tuple[int, str]]:
    found = []
    for track in midi.tracks:
        for event in track.events:
            if event.type == "meta" and event.meta_type == meta_type:
                text = event.text().strip()
                if text:
                    found.append((event.tick, text))
    found.sort(key=lambda item: item[0])
    return found[:limit]


def _flats_preferred(timing: Timing) -> bool:
    return bool(timing.keys) and timing.keys[0][1][0] < 0


def _pitch_label(note: Note, flats: bool) -> str:
    return drum_name(note.pitch) if note.drums else note_name(note.pitch, flats)


def _duration_label(ticks: int, division: int) -> str:
    return _number(ticks / division)


def short_description(midi: smf.MidiFile) -> str:
    """One line for an attachment: format, tracks, instruments, tempo, length, notes, range."""
    result = analyse(midi)
    instruments = _instrument_names(result.notes)
    tempo = f"{result.timing.bpm(result.timing.tempos[0][1]):.0f} bpm" if not midi.smpte else "SMPTE time"
    pitched = [n.pitch for n in result.notes if not n.drums]
    span = f", range {note_name(min(pitched))}-{note_name(max(pitched))}" if pitched else ""
    return (f"MIDI file (format {midi.format}): {len(midi.tracks)} tracks, {_clock(result.duration_s)} long, {tempo}, "
            f"{len(result.notes):,} notes{span}; instruments: {', '.join(instruments[:8]) or 'none'}"
            f"{' ...' if len(instruments) > 8 else ''}")[:500]


def _instrument_names(notes: list[Note]) -> list[str]:
    seen: dict[str, None] = {}
    for note in notes:
        seen.setdefault("Drums (channel 10)" if note.drums else program_name(note.program), None)
    return list(seen)


def _clock(seconds: float) -> str:
    minutes, rest = divmod(seconds, 60)
    return f"{int(minutes)}:{rest:04.1f}" if minutes else f"{rest:.1f} s"


def describe(midi: smf.MidiFile, max_notes: int = 300, name: str = "") -> str:
    """The full readable description of a MIDI file (bounded)."""
    result = analyse(midi)
    timing, notes = result.timing, result.notes
    flats = _flats_preferred(timing)
    lines = [f"MIDI file{f' {name}' if name else ''}: format {midi.format} "
             f"({['single track', 'multi-track', 'independent sequences'][midi.format]}), {len(midi.tracks)} tracks, "
             + (f"SMPTE {midi.smpte[0]} fps x {midi.smpte[1]} ticks" if midi.smpte else f"{midi.division} ticks per quarter note")]
    lines.append(f"Duration: {_clock(result.duration_s)} ({result.duration_s:.2f} s), "
                 f"{timing.bar_beat(max(0, result.end_tick - 1))[0] if result.end_tick else 0} bars")
    title = _texts(midi, smf.META_TRACK_NAME, 1)
    if title and midi.format == 1:
        lines.append(f"Title (first track name): {title[0][1][:120]}")
    copyright_text = _texts(midi, smf.META_COPYRIGHT, 1)
    if copyright_text:
        lines.append(f"Copyright: {copyright_text[0][1][:160]}")
    if not midi.smpte:
        tempos = [f"{timing.bpm(t):.1f} bpm at {timing.position(tick)} ({timing.seconds(tick):.1f} s)"
                  for tick, t in timing.tempos[:12]]
        lines.append(f"Tempo: {tempos[0].split(' at ')[0]}" if len(tempos) == 1 else
                     f"Tempo map ({len(timing.tempos)} changes): " + "; ".join(tempos)
                     + (" ..." if len(timing.tempos) > 12 else ""))
    signatures = [f"{n}/{d} at bar {timing.bar_beat(tick)[0]}" for tick, (n, d) in timing.signatures[:8]]
    lines.append("Time signature: " + "; ".join(signatures) + (" ..." if len(timing.signatures) > 8 else "")
                 + ("" if any(smf.time_signature_of(e) for t in midi.tracks for e in t.events) else " (none in the file: 4/4 assumed)"))
    if timing.keys:
        lines.append("Key signature: " + "; ".join(f"{key_name(s, m)} at bar {timing.bar_beat(tick)[0]}"
                                                    for tick, (s, m) in timing.keys[:6]))
    weights = [0.0] * 12
    for note in notes:
        if not note.drums:
            weights[note.pitch % 12] += note.end - note.start
    estimate = estimate_key(weights)
    if estimate:
        lines.append(f"Key estimated from the notes: {estimate[0]} (correlation {estimate[1]:.2f})")
    pitched = [n for n in notes if not n.drums]
    lines.append(f"Notes: {len(notes):,} ({len(pitched):,} pitched, {len(notes) - len(pitched):,} drum hits)"
                 + (f", pitch range {note_name(min(n.pitch for n in pitched), flats)} - "
                    f"{note_name(max(n.pitch for n in pitched), flats)}" if pitched else ""))
    lines.append("Instruments: " + (", ".join(_instrument_names(notes)) or "none"))

    lines.append("\nTracks:")
    by_track: dict[int, list[Note]] = defaultdict(list)
    for note in notes:
        by_track[note.track].append(note)
    for number, track in enumerate(midi.tracks):
        own = by_track.get(number, [])
        instrument_meta = next((e.text().strip() for e in track.events
                                if e.type == "meta" and e.meta_type == smf.META_INSTRUMENT_NAME), "")
        parts = [f"  {number + 1}. {track.name or '(no name)'}"]
        if instrument_meta:
            parts.append(f"instrument name '{instrument_meta[:60]}'")
        if own:
            channels = sorted({n.channel + 1 for n in own})
            programs = Counter("drums" if n.drums else program_name(n.program) for n in own)
            parts.append(f"channel {', '.join(map(str, channels))}")
            parts.append(", ".join(f"{p}" + (f" ({family_of_name(p)})" if p != "drums" else "") for p in programs))
            track_pitched = [n.pitch for n in own if not n.drums]
            parts.append(f"{len(own):,} notes"
                         + (f", {note_name(min(track_pitched), flats)}-{note_name(max(track_pitched), flats)}" if track_pitched else ""))
            first_bar, last_bar = timing.bar_beat(own[0].start)[0], timing.bar_beat(max(n.end for n in own) - 1)[0]
            parts.append(f"bar {first_bar}" if first_bar == last_bar else f"bars {first_bar}-{last_bar}")
        else:
            other = sum(1 for e in track.events if e.type != "meta")
            parts.append("no notes" + (f" ({other} other events)" if other else " (tempo / meta track)"))
        lines.append(" - ".join(parts))

    markers = _texts(midi, smf.META_MARKER, 20)
    if markers:
        lines.append("Markers: " + "; ".join(f"{timing.position(tick)} {text[:40]}" for tick, text in markers))
    lyrics = _texts(midi, smf.META_LYRIC, 400) or [(t, s) for t, s in _texts(midi, smf.META_TEXT, 400)
                                                    if not s.startswith("@")]   # .kar files carry lyrics as text events
    if lyrics:
        joined = "".join(text if text[:1] in " /\\" or text[:1].isspace() else " " + text for _, text in lyrics)
        joined = joined.replace("\\", "\n").replace("/", "\n").strip()
        lines.append(f"Lyrics / text ({len(lyrics)} events): {joined[:600]}{' ...' if len(joined) > 600 else ''}")
    if midi.warnings:
        lines.append("Warnings: " + "; ".join(midi.warnings[:5]))

    lines.append(_listing(notes, midi, timing, flats, max_notes))
    return "\n".join(lines)


def family_of_name(program_label: str) -> str:
    from engine.formats.midi.theory import GM_PROGRAMS

    return family_of(GM_PROGRAMS.index(program_label)) if program_label in GM_PROGRAMS else ""


def _listing(notes: list[Note], midi: smf.MidiFile, timing: Timing, flats: bool, max_notes: int) -> str:
    """bar:beat  note(s)  duration in beats  velocity, per track; notes starting together are one line (a chord)."""
    if not notes or max_notes <= 0:
        return ""
    out = ["\nNote listing (bar:beat, note, duration in quarter notes, velocity; C4 = middle C):"]
    lines_left = max_notes
    by_track: dict[int, list[Note]] = defaultdict(list)
    for note in notes:
        by_track[note.track].append(note)
    for number in sorted(by_track):
        if lines_left <= 0:
            break
        own = by_track[number]
        label = midi.tracks[number].name or f"track {number + 1}"
        out.append(f"[{label}]")
        groups: list[list[Note]] = []
        for note in own:
            if groups and groups[-1][0].start == note.start:
                groups[-1].append(note)
            else:
                groups.append([note])
        for index, group in enumerate(groups):
            if lines_left <= 0:
                out.append(f"  ... {len(groups) - index} more lines in this track (listing limit reached)")
                break
            names = "+".join(_pitch_label(n, flats) for n in sorted(group, key=lambda n: n.pitch))
            lengths = {_duration_label(n.end - n.start, timing.division) for n in group}
            velocity = max(n.velocity for n in group)
            out.append(f"  {timing.position(group[0].start):>8}  {names}  {'/'.join(sorted(lengths))}  v{velocity}")
            lines_left -= 1
    if lines_left <= 0 and sum(1 for _ in notes) > max_notes:
        out.append("(listing bounded; ask for a specific track or bar range to see more)")
    return "\n".join(out)
