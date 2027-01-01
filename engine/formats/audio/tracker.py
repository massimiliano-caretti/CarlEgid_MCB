"""
Tracker modules: ProTracker / Soundtracker .mod, FastTracker 2 .xm, Impulse Tracker .it, Scream Tracker 3 .s3m.

Read: title, tracker, channels, the order list (song length), patterns (rows, notes used), samples and instruments
(names: musicians often wrote messages in them), the song message (.it), the initial speed / tempo, and an
ESTIMATED playing time: the order list is played through, following the speed / tempo changes, position jumps and
pattern breaks of every row (MOD / XM: Fxx, Bxx, Dxx; S3M / IT: Axx, Txx, Bxx, Cxx), stopping when a position is
reached again (a song that loops). Pattern loops and delays are not followed (said in the result).

Every offset of the file is bounds-checked; patterns, rows, samples and the simulated rows are limited.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass, field
from pathlib import Path

from engine.formats.audio import DAMAGE_ERRORS, AudioError
from engine.formats.audio.binary import fixed_text

MAX_MODULE_BYTES = 128 * 1024 * 1024
MAX_PATTERNS = 1024
MAX_ROWS = 1024
MAX_SIMULATED_ROWS = 2_000_000
MOD_SIGNATURES = {b"M.K.": 4, b"M!K!": 4, b"M&K!": 4, b"N.T.": 4, b"FLT4": 4, b"FLT8": 8, b"CD81": 8, b"OKTA": 8,
                  b"OCTA": 8, b"FA04": 4, b"FA06": 6, b"FA08": 8}

# Normalised row events: ("speed", n), ("tempo", n), ("jump", order), ("break", row)
Event = tuple[str, int]


@dataclass
class SampleInfo:
    number: int
    name: str
    length: int = 0                  # in sample frames
    loop: bool = False
    volume: int | None = None
    rate_hz: int | None = None       # C-5 / C2 speed
    bits: int = 8
    filename: str = ""


@dataclass
class InstrumentInfo:
    number: int
    name: str
    samples: int = 0


@dataclass
class Module:
    format: str                      # "ProTracker MOD", "FastTracker 2 XM", "Impulse Tracker IT", "Scream Tracker 3 S3M"
    title: str
    tracker: str
    channels: int
    orders: list[int]
    patterns: int
    initial_speed: int
    initial_tempo: int
    samples: list[SampleInfo] = field(default_factory=list)
    instruments: list[InstrumentInfo] = field(default_factory=list)
    message: str = ""
    rows: list[int] = field(default_factory=list)                 # rows of each pattern
    notes: int = 0                   # notes played in the patterns (every pattern, not only the ordered ones)
    duration_s: float | None = None
    loops: bool = False              # the song jumps back to a position already played
    remarks: list[str] = field(default_factory=list)
    linear_frequencies: bool | None = None


def looks_like_mod(head: bytes) -> bool:
    """A 31-sample MOD signature at 1080, or a 15-sample Soundtracker header that is plausible (binary, bounded)."""
    if len(head) >= 1084:
        tag = head[1080:1084]
        if tag in MOD_SIGNATURES or (tag[2:] in (b"CH", b"CN") and tag[:2].isdigit()) or \
                (tag[:3] == b"TDZ" and tag[3:4].isdigit()) or (tag[1:] == b"CHN" and tag[:1].isdigit()):
            return True
    if len(head) < 600:
        return False
    length, orders = head[470], head[472:600]
    if not 1 <= length <= 128 or max(orders) > 63:
        return False
    for number in range(15):
        record = head[20 + 30 * number:50 + 30 * number]
        if record[25] > 64 or record[24] > 15:            # volume 0..64, finetune 0..15
            return False
    return not all(32 <= b < 127 or b in (9, 10, 13) for b in head[:600])     # a text file is not a module


def read_module(path: Path) -> Module:
    path = Path(path)
    size = path.stat().st_size
    if size > MAX_MODULE_BYTES:
        raise AudioError(f"module of {size} bytes is over the limit")
    data = path.read_bytes()
    try:
        if data.startswith(b"Extended Module:"):
            module = _read_xm(data)
        elif data.startswith(b"IMPM"):
            module = _read_it(data)
        elif data[44:48] == b"SCRM":
            module = _read_s3m(data)
        elif looks_like_mod(data[:1084]):
            module = _read_mod(data)
        else:
            raise AudioError("not a tracker module (no MOD / XM / IT / S3M header)")
    except AudioError:
        raise
    except DAMAGE_ERRORS as exc:
        raise AudioError(f"damaged module ({type(exc).__name__}: {exc})") from exc
    return module


# ---------------------------------------------------------------------------
# Playing time
# ---------------------------------------------------------------------------

def simulate(orders: list[int], patterns: dict[int, list[list[Event]]], speed: int, tempo: int,
             skip_values: tuple[int, ...] = (), end_values: tuple[int, ...] = ()) -> tuple[float, bool]:
    """(seconds, loops) of the order list played through; a row lasts speed * 2.5 / tempo seconds."""
    seconds = 0.0
    position, row = 0, 0
    visited: set[tuple[int, int]] = set()
    played = 0
    while position < len(orders) and played < MAX_SIMULATED_ROWS:
        pattern_number = orders[position]
        if pattern_number in end_values:
            break
        if pattern_number in skip_values or pattern_number not in patterns:
            position, row = position + 1, 0
            continue
        rows = patterns[pattern_number]
        if row >= len(rows):
            position, row = position + 1, 0
            continue
        if (position, row) in visited:
            return seconds, True
        visited.add((position, row))
        next_position, next_row = None, None
        for kind, value in rows[row]:
            if kind == "speed" and value > 0:
                speed = value
            elif kind == "tempo" and value >= 32:
                tempo = value
            elif kind == "jump":
                next_position, next_row = value, 0 if next_row is None else next_row
            elif kind == "break":
                next_position = position + 1 if next_position is None else next_position
                next_row = value
        seconds += speed * 2.5 / tempo
        played += 1
        if next_position is not None:
            position, row = next_position, next_row or 0
        else:
            row += 1
    return seconds, False


def _decimal_row(param: int) -> int:
    """MOD / XM / S3M pattern breaks are written in decimal digits (0x15 = row 15)."""
    return (param >> 4) * 10 + (param & 15)


def _mod_events(effect: int, param: int) -> list[Event]:
    if effect == 0x0F:
        if param == 0:
            return []
        return [("speed", param)] if param < 32 else [("tempo", param)]
    if effect == 0x0B:
        return [("jump", param)]
    if effect == 0x0D:
        return [("break", _decimal_row(param))]
    return []


# ---------------------------------------------------------------------------
# MOD
# ---------------------------------------------------------------------------

def _mod_channels(tag: bytes) -> int | None:
    if tag in MOD_SIGNATURES:
        return MOD_SIGNATURES[tag]
    if tag[2:] in (b"CH", b"CN") and tag[:2].isdigit():
        return int(tag[:2])
    if tag[1:] == b"CHN" and tag[:1].isdigit():
        return int(tag[:1])
    if tag[:3] == b"TDZ" and tag[3:4].isdigit():
        return int(tag[3:4])
    return None


def _read_mod(data: bytes) -> Module:
    channels = _mod_channels(data[1080:1084]) if len(data) >= 1084 else None
    sample_count = 31 if channels else 15
    channels = channels or 4
    if not 1 <= channels <= 64:
        raise AudioError(f"{channels} channels")
    samples = []
    for number in range(sample_count):
        record = data[20 + 30 * number:50 + 30 * number]
        name = fixed_text(record[:22])
        length, _finetune, volume, _loop_start, loop_length = struct.unpack(">HBBHH", record[22:30])
        samples.append(SampleInfo(number + 1, name, length * 2, loop_length > 1, volume))
    table = 20 + 30 * sample_count
    song_length = data[table]
    orders = list(data[table + 2:table + 130])
    pattern_count = max(orders) + 1
    pattern_start = table + 130 + (4 if sample_count == 31 else 0)
    pattern_bytes = 64 * channels * 4
    if pattern_start + pattern_count * pattern_bytes > len(data):
        raise AudioError("truncated MOD patterns")
    patterns: dict[int, list[list[Event]]] = {}
    notes = 0
    for number in range(pattern_count):
        rows = []
        base = pattern_start + number * pattern_bytes
        for row in range(64):
            events: list[Event] = []
            for channel in range(channels):
                cell = data[base + (row * channels + channel) * 4:base + (row * channels + channel) * 4 + 4]
                if ((cell[0] & 0x0F) << 8 | cell[1]) > 0:
                    notes += 1
                events += _mod_events(cell[2] & 0x0F, cell[3])
            rows.append(events)
        patterns[number] = rows
    orders = orders[:max(1, min(song_length, 128))]
    module = Module("ProTracker MOD" if sample_count == 31 else "Soundtracker MOD (15 samples)",
                    fixed_text(data[:20]), "ProTracker / compatible" if sample_count == 31 else "Soundtracker",
                    channels, orders, pattern_count, 6, 125, samples, rows=[64] * pattern_count, notes=notes)
    module.duration_s, module.loops = simulate(orders, patterns, 6, 125)
    return module


# ---------------------------------------------------------------------------
# XM
# ---------------------------------------------------------------------------

def _read_xm(data: bytes) -> Module:
    title = fixed_text(data[17:37])
    tracker = fixed_text(data[38:58])
    version, header_size = struct.unpack_from("<HI", data, 58)
    (song_length, _restart, channels, pattern_count, instrument_count, flags, speed,
     tempo) = struct.unpack_from("<8H", data, 64)
    if channels > 64 or pattern_count > MAX_PATTERNS or instrument_count > 256:
        raise AudioError("XM header out of range")
    orders = list(data[80:80 + min(song_length, 256)])
    position = 60 + header_size
    patterns: dict[int, list[list[Event]]] = {}
    rows_of: list[int] = []
    notes = 0
    for number in range(pattern_count):
        length, _packing, rows, packed = struct.unpack_from("<IBHH", data, position)
        position += length
        if rows > MAX_ROWS:
            raise AudioError(f"XM pattern of {rows} rows")
        body = data[position:position + packed]
        position += packed
        decoded, count = _xm_pattern(body, rows, channels)
        patterns[number] = decoded
        rows_of.append(rows)
        notes += count
    instruments, samples = [], []
    for number in range(instrument_count):
        if position + 29 > len(data):
            break
        size = struct.unpack_from("<I", data, position)[0]
        name = fixed_text(data[position + 4:position + 26])
        sample_count = struct.unpack_from("<H", data, position + 27)[0]
        instruments.append(InstrumentInfo(number + 1, name, sample_count))
        if sample_count == 0:
            position += max(size, 29)
            continue
        header_size = struct.unpack_from("<I", data, position + 29)[0]
        position += size
        total = 0
        for _ in range(min(sample_count, 64)):
            record = data[position:position + 40]
            length, _loop_start, _loop_length, volume, _finetune, kind = struct.unpack_from("<IIIBbB", record)
            bits = 16 if kind & 0x10 else 8
            samples.append(SampleInfo(len(samples) + 1, fixed_text(record[18:40]), length // (bits // 8),
                                      bool(kind & 3), volume, None, bits))
            total += length
            position += max(header_size, 40)
        position += total
    module = Module("FastTracker 2 XM", title, tracker or "FastTracker 2", channels, orders, pattern_count, speed or 6,
                    tempo or 125, samples, instruments, rows=rows_of, notes=notes,
                    linear_frequencies=bool(flags & 1))
    if version < 0x0104:
        module.remarks.append(f"XM version {version >> 8}.{version & 0xFF:02d} (older than 1.04)")
    module.duration_s, module.loops = simulate(orders, patterns, module.initial_speed, module.initial_tempo)
    return module


def _xm_pattern(body: bytes, rows: int, channels: int) -> tuple[list[list[Event]], int]:
    decoded: list[list[Event]] = []
    position = 0
    notes = 0
    for _row in range(rows):
        events: list[Event] = []
        for _channel in range(channels):
            if position >= len(body):
                break
            first = body[position]
            position += 1
            note = effect = param = 0
            if first & 0x80:
                if first & 1:
                    note, position = body[position], position + 1
                position += (1 if first & 2 else 0) + (1 if first & 4 else 0)        # instrument, volume
                if first & 8:
                    effect, position = body[position], position + 1
                if first & 16:
                    param, position = body[position], position + 1
            else:
                note = first
                effect, param = body[position + 2:position + 4]
                position += 4
            if 0 < note < 97:
                notes += 1
            events += _mod_events(effect, param)
        decoded.append(events)
    return decoded, notes


# ---------------------------------------------------------------------------
# S3M
# ---------------------------------------------------------------------------

def _read_s3m(data: bytes) -> Module:
    title = fixed_text(data[:28])
    order_count, instrument_count, pattern_count, _flags, version = struct.unpack_from("<5H", data, 32)
    speed, tempo = data[49], data[50]
    if pattern_count > MAX_PATTERNS or instrument_count > 256:
        raise AudioError("S3M header out of range")
    channel_settings = data[64:96]
    channels = sum(1 for value in channel_settings if value < 16)
    orders = list(data[96:96 + order_count])
    pointers = 96 + order_count
    samples = []
    for number in range(instrument_count):
        offset = struct.unpack_from("<H", data, pointers + 2 * number)[0] * 16
        record = data[offset:offset + 80]
        if len(record) < 80:
            continue
        kind = record[0]
        length, _loop_begin, _loop_end = struct.unpack_from("<III", record, 16)
        sample_flags = record[31]
        rate = struct.unpack_from("<I", record, 32)[0]
        samples.append(SampleInfo(number + 1, fixed_text(record[48:76]), length if kind == 1 else 0,
                                  bool(sample_flags & 1), record[28], rate or None, 16 if sample_flags & 4 else 8,
                                  fixed_text(record[1:13])))
    patterns: dict[int, list[list[Event]]] = {}
    notes = 0
    pattern_pointers = pointers + 2 * instrument_count
    for number in range(pattern_count):
        offset = struct.unpack_from("<H", data, pattern_pointers + 2 * number)[0] * 16
        if offset == 0:
            patterns[number] = [[] for _ in range(64)]
            continue
        length = struct.unpack_from("<H", data, offset)[0]
        body = data[offset + 2:offset + 2 + length]
        decoded, count = _s3m_pattern(body)
        patterns[number] = decoded
        notes += count
    tracker = {1: "Scream Tracker", 2: "Imago Orpheus", 3: "Impulse Tracker", 4: "Schism Tracker",
               5: "OpenMPT"}.get(version >> 12, "Scream Tracker 3 compatible")
    module = Module("Scream Tracker 3 S3M", title, f"{tracker} {version >> 8 & 15}.{version & 0xFF:02x}", channels,
                    [o for o in orders if o != 254 and o != 255] or orders, pattern_count, speed or 6, tempo or 125,
                    samples, rows=[64] * pattern_count, notes=notes)
    module.duration_s, module.loops = simulate(orders, patterns, module.initial_speed, module.initial_tempo,
                                               skip_values=(254,), end_values=(255,))
    return module


def _s3m_pattern(body: bytes) -> tuple[list[list[Event]], int]:
    decoded: list[list[Event]] = []
    position = 0
    notes = 0
    for _row in range(64):
        events: list[Event] = []
        while position < len(body):
            what = body[position]
            position += 1
            if what == 0:
                break
            if what & 32:
                note = body[position]
                position += 2
                if note < 254:
                    notes += 1
            if what & 64:
                position += 1
            if what & 128:
                command, info = body[position], body[position + 1]
                position += 2
                events += _letter_events(command, info, decimal_break=True)
        decoded.append(events)
    return decoded, notes


def _letter_events(command: int, info: int, decimal_break: bool) -> list[Event]:
    """S3M / IT commands: A (1) speed, B (2) jump, C (3) break, T (20) tempo."""
    if command == 1 and info:
        return [("speed", info)]
    if command == 2:
        return [("jump", info)]
    if command == 3:
        return [("break", _decimal_row(info) if decimal_break else info)]
    if command == 20 and info >= 32:
        return [("tempo", info)]
    return []


# ---------------------------------------------------------------------------
# IT
# ---------------------------------------------------------------------------

def _read_it(data: bytes) -> Module:
    title = fixed_text(data[4:30])
    (order_count, instrument_count, sample_count, pattern_count, created_with, _compatible, flags, special) = \
        struct.unpack_from("<8H", data, 32)
    speed, tempo = data[50], data[51]
    message_length, message_offset = struct.unpack_from("<HI", data, 54)
    if pattern_count > MAX_PATTERNS or instrument_count > 256 or sample_count > 256:
        raise AudioError("IT header out of range")
    channel_pan = data[64:128]
    channels_declared = sum(1 for value in channel_pan if value < 128)
    orders = list(data[192:192 + order_count])
    pointers = 192 + order_count
    instrument_offsets = struct.unpack_from(f"<{instrument_count}I", data, pointers)
    sample_offsets = struct.unpack_from(f"<{sample_count}I", data, pointers + 4 * instrument_count)
    pattern_offsets = struct.unpack_from(f"<{pattern_count}I", data, pointers + 4 * (instrument_count + sample_count))
    instruments = []
    for number, offset in enumerate(instrument_offsets):
        record = data[offset:offset + 64]
        if record[:4] == b"IMPI":
            instruments.append(InstrumentInfo(number + 1, fixed_text(record[32:58])))
    samples = []
    for number, offset in enumerate(sample_offsets):
        record = data[offset:offset + 80]
        if record[:4] != b"IMPS" or len(record) < 64:
            continue
        sample_flags = record[18]
        length, _loop_begin, _loop_end, rate = struct.unpack_from("<4I", record, 48)
        samples.append(SampleInfo(number + 1, fixed_text(record[20:46]), length, bool(sample_flags & 16), record[19],
                                  rate or None, 16 if sample_flags & 2 else 8, fixed_text(record[4:16])))
    patterns: dict[int, list[list[Event]]] = {}
    rows_of: list[int] = []
    notes = 0
    used_channels: set[int] = set()
    for number, offset in enumerate(pattern_offsets):
        if offset == 0:
            patterns[number] = [[] for _ in range(64)]
            rows_of.append(64)
            continue
        length, rows = struct.unpack_from("<HH", data, offset)
        if rows > MAX_ROWS:
            raise AudioError(f"IT pattern of {rows} rows")
        decoded, count = _it_pattern(data[offset + 8:offset + 8 + length], rows, used_channels)
        patterns[number] = decoded
        rows_of.append(rows)
        notes += count
    message = ""
    if special & 1 and message_length and message_offset + message_length <= len(data):
        message = data[message_offset:message_offset + message_length].split(b"\0", 1)[0].decode(
            "cp437", "replace").replace("\r", "\n").strip()
    tracker = "Impulse Tracker" if created_with >> 12 == 0 else {1: "Schism Tracker", 5: "OpenMPT",
                                                                  8: "Tracker (8xxx)"}.get(created_with >> 12, "IT compatible")
    module = Module("Impulse Tracker IT", title, f"{tracker} {created_with >> 8 & 15}.{created_with & 0xFF:02x}",
                    len(used_channels) or channels_declared, [o for o in orders if o not in (254, 255)] or orders,
                    pattern_count, speed or 6, tempo or 125, samples, instruments, message, rows_of, notes,
                    linear_frequencies=bool(flags & 8))
    if not flags & 4:
        module.remarks.append("sample mode (no instruments)")
    module.duration_s, module.loops = simulate(orders, patterns, module.initial_speed, module.initial_tempo,
                                               skip_values=(254,), end_values=(255,))
    return module


def _it_pattern(body: bytes, rows: int, used_channels: set[int]) -> tuple[list[list[Event]], int]:
    decoded: list[list[Event]] = []
    masks = [0] * 64
    last_command = [(0, 0)] * 64
    position = 0
    notes = 0
    for _row in range(rows):
        events: list[Event] = []
        while position < len(body):
            variable = body[position]
            position += 1
            if variable == 0:
                break
            channel = (variable - 1) & 63
            if variable & 128:
                masks[channel] = body[position]
                position += 1
            mask = masks[channel]
            used_channels.add(channel)
            if mask & 1:
                if body[position] < 120:
                    notes += 1
                position += 1
            if mask & 2:
                position += 1
            if mask & 4:
                position += 1
            command = None
            if mask & 8:
                command = (body[position], body[position + 1])
                last_command[channel] = command
                position += 2
            if mask & 16:
                notes += 1
            if mask & 128:
                command = last_command[channel]
            if command is not None:
                events += _letter_events(command[0], command[1], decimal_break=False)
        decoded.append(events)
    return decoded, notes
