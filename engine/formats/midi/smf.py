"""
Standard MIDI File (SMF) reader and writer in pure Python.

Layout of a file: an "MThd" header chunk (format 0 = one track, 1 = several tracks played together, 2 = independent
sequences; the number of tracks; the division = ticks per quarter note, or SMPTE frames x ticks per frame) and then
"MTrk" chunks. A track is a list of (delta time, event): the delta is a variable-length quantity (7 bits per byte,
high bit = more bytes follow, at most 4 bytes), the event is
  - a channel message: status 0x80-0xEF (type in the high nibble, channel 0-15 in the low one) + 1 or 2 data bytes;
    "running status": a data byte where a status is expected repeats the previous channel status;
  - a system exclusive message: 0xF0 / 0xF7 + length + bytes (skipped: read past, kept as an opaque event);
  - a meta event: 0xFF + type + length + bytes (tempo, time signature, key signature, names, lyrics, markers, end of
    track...).
Other chunk types are skipped; a RIFF "RMID" wrapper is opened.

Untrusted input: only bytes are parsed (nothing runs); every length is checked against the bytes really left; a
file larger than `max_bytes`, more than MAX_TRACKS tracks or more than `max_events` events in total is refused with a
MidiError (a ValueError) that says why. A truncated last track is read up to where the bytes end (noted in
MidiFile.warnings) rather than refused, as other players do.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass, field

MAX_FILE_BYTES = 16 * 1024 * 1024
MAX_EVENTS = 1_000_000
MAX_TRACKS = 1024
MAX_META_BYTES = 1024 * 1024        # a single meta / sysex payload larger than this is not kept in memory

# Channel message types (high nibble) -> (name, number of data bytes)
CHANNEL_TYPES = {
    0x80: ("note_off", 2), 0x90: ("note_on", 2), 0xA0: ("poly_aftertouch", 2), 0xB0: ("control_change", 2),
    0xC0: ("program_change", 1), 0xD0: ("channel_aftertouch", 1), 0xE0: ("pitch_bend", 2),
}
CHANNEL_STATUS = {name: status for status, (name, _) in CHANNEL_TYPES.items()}

# Meta event types
META_SEQUENCE_NUMBER = 0x00
META_TEXT = 0x01
META_COPYRIGHT = 0x02
META_TRACK_NAME = 0x03
META_INSTRUMENT_NAME = 0x04
META_LYRIC = 0x05
META_MARKER = 0x06
META_CUE = 0x07
META_CHANNEL_PREFIX = 0x20
META_PORT = 0x21
META_END_OF_TRACK = 0x2F
META_TEMPO = 0x51
META_SMPTE_OFFSET = 0x54
META_TIME_SIGNATURE = 0x58
META_KEY_SIGNATURE = 0x59
META_SEQUENCER = 0x7F
TEXT_METAS = {META_TEXT, META_COPYRIGHT, META_TRACK_NAME, META_INSTRUMENT_NAME, META_LYRIC, META_MARKER, META_CUE}

DEFAULT_TEMPO = 500_000             # microseconds per quarter note = 120 bpm


class MidiError(ValueError):
    """A file that is not a readable MIDI file, or a score that cannot be written; the text says why."""


@dataclass
class Event:
    """
    One event of a track at an absolute tick. type: a channel message name (note_on, note_off, control_change,
    program_change, pitch_bend, poly_aftertouch, channel_aftertouch), "meta" or "sysex".
    Channel messages: channel 0-15 and data (1 or 2 bytes). Meta: meta_type and payload. Sysex: payload (opaque).
    """
    tick: int
    type: str
    channel: int = 0
    data: tuple[int, ...] = ()
    meta_type: int = 0
    payload: bytes = b""

    def text(self) -> str:
        """The payload of a text meta event, decoded (MIDI text is usually Latin-1 or UTF-8)."""
        try:
            return self.payload.decode("utf-8")
        except UnicodeDecodeError:
            return self.payload.decode("latin-1")


@dataclass
class Track:
    events: list[Event] = field(default_factory=list)

    @property
    def name(self) -> str:
        for event in self.events:
            if event.type == "meta" and event.meta_type == META_TRACK_NAME:
                return event.text().strip()
        return ""

    @property
    def end_tick(self) -> int:
        return self.events[-1].tick if self.events else 0


@dataclass
class MidiFile:
    format: int = 1
    division: int = 480                     # ticks per quarter note (when smpte is None)
    tracks: list[Track] = field(default_factory=list)
    smpte: tuple[int, int] | None = None    # (frames per second, ticks per frame) for SMPTE time division
    warnings: list[str] = field(default_factory=list)

    @property
    def event_count(self) -> int:
        return sum(len(t.events) for t in self.tracks)


# ---------------------------------------------------------------------------
# Reading
# ---------------------------------------------------------------------------

class _Cursor:
    def __init__(self, data: bytes, start: int, end: int):
        self.data, self.pos, self.end = data, start, end

    def left(self) -> int:
        return self.end - self.pos

    def byte(self) -> int:
        if self.pos >= self.end:
            raise EOFError
        value = self.data[self.pos]
        self.pos += 1
        return value

    def take(self, count: int) -> bytes:
        if count < 0 or self.pos + count > self.end:
            raise EOFError
        chunk = self.data[self.pos:self.pos + count]
        self.pos += count
        return chunk

    def vlq(self) -> int:
        """Variable-length quantity: at most 4 bytes (28 bits), as the standard requires."""
        value = 0
        for _ in range(4):
            byte = self.byte()
            value = (value << 7) | (byte & 0x7F)
            if not byte & 0x80:
                return value
        raise MidiError("a variable-length number is longer than 4 bytes (corrupted file)")


def _unwrap_riff(data: bytes) -> bytes:
    """A RIFF RMID file carries the SMF in its "data" chunk."""
    if data[:4] != b"RIFF" or data[8:12] != b"RMID":
        return data
    pos = 12
    while pos + 8 <= len(data):
        kind, size = data[pos:pos + 4], struct.unpack_from("<I", data, pos + 4)[0]
        if kind == b"data":
            return data[pos + 8:pos + 8 + size]
        pos += 8 + size + (size & 1)
    raise MidiError("RIFF RMID file without a MIDI data chunk")


def read_midi_bytes(data: bytes, max_bytes: int = MAX_FILE_BYTES, max_events: int = MAX_EVENTS) -> MidiFile:
    """Parses the bytes of a MIDI file; MidiError with a readable reason when they are not one."""
    if len(data) > max_bytes:
        raise MidiError(f"file too large to read as MIDI ({len(data):,} bytes, limit {max_bytes:,})")
    data = _unwrap_riff(data)
    start = data.find(b"MThd", 0, 4096)          # some files carry a few junk bytes before the header
    if start < 0:
        raise MidiError("not a MIDI file (no MThd header)")
    if start + 14 > len(data):
        raise MidiError("MIDI header truncated")
    header_length = struct.unpack_from(">I", data, start + 4)[0]
    if header_length < 6 or start + 8 + header_length > len(data):
        raise MidiError("MIDI header length not valid")
    fmt, declared_tracks, division = struct.unpack_from(">HHH", data, start + 8)
    if fmt > 2:
        raise MidiError(f"unknown MIDI format {fmt} (only 0, 1 and 2 exist)")
    midi = MidiFile(format=fmt, division=division)
    if division & 0x8000:
        frames = 256 - (division >> 8)           # the high byte is a negative two's-complement frame rate
        ticks = division & 0xFF
        if frames not in (24, 25, 29, 30) or ticks == 0:
            raise MidiError("SMPTE time division not valid")
        midi.smpte = (frames, ticks)
    elif division == 0:
        raise MidiError("time division of 0 ticks per quarter note")
    if declared_tracks > MAX_TRACKS:
        raise MidiError(f"too many tracks ({declared_tracks}, limit {MAX_TRACKS})")
    pos = start + 8 + header_length
    total_events = 0
    while pos + 8 <= len(data) and len(midi.tracks) < max(declared_tracks, 1) + 64:
        kind = data[pos:pos + 4]
        length = struct.unpack_from(">I", data, pos + 4)[0]
        body_start = pos + 8
        body_end = body_start + length
        if body_end > len(data):
            midi.warnings.append(f"chunk {kind!r} truncated: {length:,} bytes declared, {len(data) - body_start:,} present")
            body_end = len(data)
        if kind == b"MTrk":
            track = _read_track(_Cursor(data, body_start, body_end), max_events - total_events, max_events,
                                midi.warnings, len(midi.tracks) + 1)
            total_events += len(track.events)
            midi.tracks.append(track)
            if len(midi.tracks) > MAX_TRACKS:
                raise MidiError(f"too many tracks (limit {MAX_TRACKS})")
        pos = body_end
    if not midi.tracks:
        raise MidiError("MIDI file without tracks")
    if declared_tracks and len(midi.tracks) != declared_tracks:
        midi.warnings.append(f"the header declares {declared_tracks} tracks, {len(midi.tracks)} found")
    return midi


def _read_track(cursor: _Cursor, budget: int, limit: int, warnings: list[str], number: int) -> Track:
    track = Track()
    tick = 0
    running = None
    try:
        while cursor.left() > 0:
            tick += cursor.vlq()
            status = cursor.byte()
            if status < 0x80:                           # running status: this byte is the first data byte
                if running is None:
                    raise MidiError("data byte without a status (corrupted track)")
                first, status = status, running
            else:
                first = None
            if status == 0xFF:
                meta_type = cursor.byte()
                length = cursor.vlq()
                payload = cursor.take(length)
                if length > MAX_META_BYTES:              # bounds-checked above; too large to keep in memory
                    payload = b""
                track.events.append(Event(tick, "meta", meta_type=meta_type, payload=payload))
                if meta_type == META_END_OF_TRACK:
                    break
            elif status in (0xF0, 0xF7):
                length = cursor.vlq()
                payload = cursor.take(length)           # system exclusive: kept opaque, never interpreted
                track.events.append(Event(tick, "sysex", payload=payload[:MAX_META_BYTES]))
                running = None
            elif status >= 0xF0:
                raise MidiError(f"status byte 0x{status:02X} is not allowed in a MIDI file")
            else:
                name, count = CHANNEL_TYPES[status & 0xF0]
                values = [first if first is not None else cursor.byte()]
                if count == 2:
                    values.append(cursor.byte())
                if any(v > 0x7F for v in values):
                    raise MidiError("a data byte has its high bit set (corrupted track)")
                track.events.append(Event(tick, name, channel=status & 0x0F, data=tuple(values)))
                running = status
            if len(track.events) > budget:
                raise MidiError(f"too many events (limit {limit:,} in total)")
    except EOFError:
        warnings.append(f"track {number}: ended without its end-of-track event (read up to the last full event)")
    return track


def read_midi(path, max_bytes: int = MAX_FILE_BYTES, max_events: int = MAX_EVENTS) -> MidiFile:
    from pathlib import Path

    path = Path(path)
    size = path.stat().st_size
    if size > max_bytes:
        raise MidiError(f"file too large to read as MIDI ({size:,} bytes, limit {max_bytes:,})")
    return read_midi_bytes(path.read_bytes(), max_bytes, max_events)


# ---------------------------------------------------------------------------
# Writing
# ---------------------------------------------------------------------------

def vlq_bytes(value: int) -> bytes:
    if value < 0 or value > 0x0FFFFFFF:
        raise MidiError(f"delta time {value} out of range")
    out = [value & 0x7F]
    value >>= 7
    while value:
        out.append((value & 0x7F) | 0x80)
        value >>= 7
    return bytes(reversed(out))


def _track_bytes(track: Track, running_status: bool) -> bytes:
    out = bytearray()
    previous_tick = 0
    running = None
    events = sorted(track.events, key=lambda e: e.tick)            # stable: same-tick order is kept
    if not events or not (events[-1].type == "meta" and events[-1].meta_type == META_END_OF_TRACK):
        events.append(Event(events[-1].tick if events else 0, "meta", meta_type=META_END_OF_TRACK))
    for event in events:
        if event.tick < previous_tick:
            raise MidiError("events out of order")
        out += vlq_bytes(event.tick - previous_tick)
        previous_tick = event.tick
        if event.type == "meta":
            out += bytes([0xFF, event.meta_type & 0x7F]) + vlq_bytes(len(event.payload)) + event.payload
            running = None
        elif event.type == "sysex":
            payload = event.payload if event.payload.endswith(b"\xF7") else event.payload + b"\xF7"
            out += b"\xF0" + vlq_bytes(len(payload)) + payload
            running = None
        else:
            status = CHANNEL_STATUS.get(event.type)
            if status is None or not 0 <= event.channel <= 15:
                raise MidiError(f"unknown event {event.type} on channel {event.channel}")
            status |= event.channel
            if any(not 0 <= v <= 127 for v in event.data):
                raise MidiError(f"{event.type} data {event.data} out of range 0-127")
            if status != running or not running_status:
                out.append(status)
            out += bytes(event.data)
            running = status
        if event.type == "meta" and event.meta_type == META_END_OF_TRACK:
            break
    return b"MTrk" + struct.pack(">I", len(out)) + bytes(out)


def write_midi_bytes(midi: MidiFile, running_status: bool = True) -> bytes:
    if midi.format not in (0, 1, 2):
        raise MidiError("format must be 0, 1 or 2")
    if midi.format == 0 and len(midi.tracks) != 1:
        raise MidiError("a format 0 file has exactly one track")
    if not 1 <= midi.division <= 0x7FFF:
        raise MidiError("division must be 1-32767 ticks per quarter note")
    header = b"MThd" + struct.pack(">IHHH", 6, midi.format, len(midi.tracks), midi.division)
    return header + b"".join(_track_bytes(track, running_status) for track in midi.tracks)


def write_midi(midi: MidiFile, path, running_status: bool = True):
    from pathlib import Path

    path = Path(path)
    path.write_bytes(write_midi_bytes(midi, running_status))
    return path


# ---------------------------------------------------------------------------
# Meta event helpers
# ---------------------------------------------------------------------------

def meta_text(tick: int, meta_type: int, text: str) -> Event:
    return Event(tick, "meta", meta_type=meta_type, payload=text.encode("utf-8"))


def meta_tempo(tick: int, bpm: float) -> Event:
    microseconds = max(1, min(0xFFFFFF, round(60_000_000 / bpm)))
    return Event(tick, "meta", meta_type=META_TEMPO, payload=microseconds.to_bytes(3, "big"))


def meta_time_signature(tick: int, numerator: int, denominator: int) -> Event:
    power = max(0, denominator.bit_length() - 1)
    return Event(tick, "meta", meta_type=META_TIME_SIGNATURE, payload=bytes([numerator, power, 24, 8]))


def meta_key_signature(tick: int, sharps: int, minor: bool) -> Event:
    return Event(tick, "meta", meta_type=META_KEY_SIGNATURE, payload=struct.pack(">bB", sharps, 1 if minor else 0))


def tempo_of(event: Event) -> int | None:
    """Microseconds per quarter note of a tempo meta event (None when malformed or zero)."""
    if event.type == "meta" and event.meta_type == META_TEMPO and len(event.payload) >= 3:
        value = int.from_bytes(event.payload[:3], "big")
        return value or None
    return None


def time_signature_of(event: Event) -> tuple[int, int] | None:
    if event.type == "meta" and event.meta_type == META_TIME_SIGNATURE and len(event.payload) >= 2:
        numerator, power = event.payload[0], event.payload[1]
        if numerator and power <= 6:
            return numerator, 2 ** power
    return None


def key_signature_of(event: Event) -> tuple[int, bool] | None:
    if event.type == "meta" and event.meta_type == META_KEY_SIGNATURE and len(event.payload) >= 2:
        sharps, mode = struct.unpack(">bB", event.payload[:2])
        if -7 <= sharps <= 7:
            return sharps, bool(mode)
    return None
