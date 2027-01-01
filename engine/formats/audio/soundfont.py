"""
SoundFont 2 (.sf2) and its compressed variant .sf3 (samples stored as Ogg Vorbis), read without any library.

A SoundFont is a RIFF "sfbk" file with three lists:
  INFO   ifil (format version), INAM (name), isng (sound engine), ICRD (date), IENG (author), IPRD (product),
         ICOP (copyright), ICMT (comment), ISFT (the program that wrote it)
  sdta   smpl: the sample data (16-bit PCM; in .sf3 the Ogg Vorbis streams), sm24: the extra 8 bits of 24-bit samples
  pdta   the "hydra": phdr (presets: name, bank, program), pbag / pgen (preset zones and their generators: which
         instrument, key and velocity ranges), inst / ibag / igen (instrument zones: which sample, key ranges, root
         key, loop mode), shdr (samples: name, start / end / loop in the data, rate, original pitch, type)

Only the chunk headers and the hydra are read (the sample data of a 100+ MB SoundFont is never loaded, except one
sample on request for the built-in audition player). Every index is bounds-checked; counts are limited.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass, field
from pathlib import Path

from engine.formats.audio import DAMAGE_ERRORS, AudioError
from engine.formats.audio.binary import FileBytes, fixed_text

MAX_RECORDS = 200_000
GEN_KEY_RANGE, GEN_VEL_RANGE, GEN_INSTRUMENT, GEN_SAMPLE_ID = 43, 44, 41, 53
GEN_SAMPLE_MODES, GEN_ROOT_KEY, GEN_COARSE, GEN_FINE = 54, 58, 51, 52
SAMPLE_TYPES = {1: "mono", 2: "right", 4: "left", 8: "linked"}
INFO_NAMES = {b"INAM": "name", b"isng": "engine", b"ICRD": "date", b"IENG": "author", b"IPRD": "product",
              b"ICOP": "copyright", b"ICMT": "comment", b"ISFT": "software", b"irom": "ROM"}


@dataclass
class Zone:
    key_range: tuple[int, int] = (0, 127)
    vel_range: tuple[int, int] = (0, 127)
    target: int | None = None        # instrument index (preset zone) or sample index (instrument zone)
    root_key: int | None = None      # overridingRootKey
    loop_mode: int = 0               # 0 no loop, 1 continuous, 3 loop until release
    tune_cents: int = 0              # coarse * 100 + fine
    is_global: bool = False


@dataclass
class Sample:
    index: int
    name: str
    start: int
    end: int
    loop_start: int
    loop_end: int
    rate: int
    pitch: int
    correction: int
    kind: int

    @property
    def compressed(self) -> bool:
        return bool(self.kind & 0x10)

    @property
    def frames(self) -> int:
        return max(0, self.end - self.start)


@dataclass
class Instrument:
    index: int
    name: str
    zones: list[Zone] = field(default_factory=list)


@dataclass
class Preset:
    name: str
    program: int
    bank: int
    zones: list[Zone] = field(default_factory=list)


@dataclass
class SoundFont:
    path: Path
    version: str
    info: dict[str, str]
    presets: list[Preset]
    instruments: list[Instrument]
    samples: list[Sample]
    sample_data_offset: int          # smpl chunk payload in the file
    sample_data_size: int
    has_24bit: bool
    compressed: bool                 # an .sf3 (Ogg Vorbis samples)
    notes: list[str] = field(default_factory=list)


def _chunks(data, start: int, end: int):
    position = start
    count = 0
    while position + 8 <= end:
        header = data[position:position + 8]
        kind, size = header[:4], struct.unpack("<I", header[4:])[0]
        yield kind, position + 8, size
        position += 8 + size + (size & 1)
        count += 1
        if count > 10000:
            raise AudioError("too many RIFF chunks")


def read_soundfont(path: Path) -> SoundFont:
    path = Path(path)
    size = path.stat().st_size
    try:
        with open(path, "rb") as handle:
            return _read(path, FileBytes(handle, size), size)
    except AudioError:
        raise
    except DAMAGE_ERRORS as exc:
        raise AudioError(f"damaged SoundFont ({type(exc).__name__}: {exc})") from exc


def _read(path: Path, data: FileBytes, size: int) -> SoundFont:
    head = data[0:12]
    if head[:4] != b"RIFF" or head[8:12] != b"sfbk":
        raise AudioError("not a SoundFont (no RIFF sfbk header)")
    end = min(size, 8 + struct.unpack("<I", head[4:8])[0])
    info: dict[str, str] = {}
    version = ""
    hydra: dict[bytes, bytes] = {}
    smpl_offset = smpl_size = 0
    has_24 = False
    for kind, body, length in _chunks(data, 12, end):
        if kind != b"LIST":
            continue
        list_type = data[body:body + 4]
        for sub, sub_body, sub_length in _chunks(data, body + 4, min(end, body + length)):
            if list_type == b"INFO":
                payload = data[sub_body:sub_body + min(sub_length, 65536)]
                if sub == b"ifil" and len(payload) >= 4:
                    major, minor = struct.unpack("<HH", payload[:4])
                    version = f"{major}.{minor:02d}"
                elif sub in INFO_NAMES:
                    info[INFO_NAMES[sub]] = fixed_text(payload, "latin-1")
            elif list_type == b"sdta":
                if sub == b"smpl":
                    smpl_offset, smpl_size = sub_body, sub_length
                elif sub == b"sm24":
                    has_24 = sub_length > 0
            elif list_type == b"pdta":
                if sub_length > MAX_RECORDS * 46:
                    raise AudioError(f"SoundFont table {sub.decode('latin-1')} over the limit")
                hydra[sub] = data[sub_body:sub_body + sub_length]
    for name in (b"phdr", b"pbag", b"pgen", b"inst", b"ibag", b"igen", b"shdr"):
        if name not in hydra:
            raise AudioError(f"SoundFont without its {name.decode()} table")
    samples = _samples(hydra[b"shdr"])
    instruments = _instruments(hydra[b"inst"], hydra[b"ibag"], hydra[b"igen"])
    presets = _presets(hydra[b"phdr"], hydra[b"pbag"], hydra[b"pgen"])
    compressed = any(s.compressed for s in samples)
    font = SoundFont(path, version, info, presets, instruments, samples, smpl_offset, smpl_size, has_24, compressed)
    if version.startswith("3") or compressed:
        font.notes.append("SF3: the samples are Ogg Vorbis compressed (FluidSynth plays them; CarlEgid's own "
                          "player does not)")
    return font


def _records(table: bytes, size: int) -> list[bytes]:
    count = len(table) // size
    if count > MAX_RECORDS:
        raise AudioError("too many SoundFont records")
    return [table[i * size:(i + 1) * size] for i in range(count)]


def _check_ascending(indices: list[int], what: str) -> None:
    """
    The bag / generator indices of a table must not decrease (the SoundFont specification; FluidSynth refuses such a
    file too): with ranges that overlap, a hostile file would make every preset walk the whole table (hours of CPU).
    """
    if any(later < earlier for earlier, later in zip(indices, indices[1:])):
        raise AudioError(f"damaged SoundFont: the {what} indices are not in ascending order")


def _zones(bags: list[bytes], gens: list[bytes], first: int, last: int, target_gen: int) -> list[Zone]:
    zones = []
    for bag in range(first, min(last, len(bags) - 1)):
        start, _mod = struct.unpack("<HH", bags[bag])
        stop, _mod = struct.unpack("<HH", bags[bag + 1])
        zone = Zone()
        coarse = fine = 0
        for gen in gens[start:min(stop, len(gens))]:
            oper, = struct.unpack("<H", gen[:2])
            if oper in (GEN_KEY_RANGE, GEN_VEL_RANGE):
                low, high = gen[2], gen[3]
                if oper == GEN_KEY_RANGE:
                    zone.key_range = (low, high)
                else:
                    zone.vel_range = (low, high)
                continue
            amount, = struct.unpack("<h", gen[2:4])
            if oper == target_gen:
                zone.target = struct.unpack("<H", gen[2:4])[0]
            elif oper == GEN_ROOT_KEY and 0 <= amount <= 127:
                zone.root_key = amount
            elif oper == GEN_SAMPLE_MODES:
                zone.loop_mode = amount & 3
            elif oper == GEN_COARSE:
                coarse = amount
            elif oper == GEN_FINE:
                fine = amount
        zone.tune_cents = coarse * 100 + fine
        zone.is_global = zone.target is None
        zones.append(zone)
    return zones


def _presets(phdr: bytes, pbag: bytes, pgen: bytes) -> list[Preset]:
    records = _records(phdr, 38)
    bags, gens = _records(pbag, 4), _records(pgen, 4)
    _check_ascending([struct.unpack("<H", record[24:26])[0] for record in records], "preset bag")
    _check_ascending([struct.unpack("<H", bag[:2])[0] for bag in bags], "preset generator")
    presets = []
    for index, record in enumerate(records[:-1]):                   # the last record is the terminal "EOP"
        program, bank, bag = struct.unpack("<HHH", record[20:26])
        next_bag = struct.unpack("<H", records[index + 1][24:26])[0]
        presets.append(Preset(fixed_text(record[:20]), program, bank,
                              _zones(bags, gens, bag, next_bag, GEN_INSTRUMENT)))
    return sorted(presets, key=lambda p: (p.bank, p.program))


def _instruments(inst: bytes, ibag: bytes, igen: bytes) -> list[Instrument]:
    records = _records(inst, 22)
    bags, gens = _records(ibag, 4), _records(igen, 4)
    _check_ascending([struct.unpack("<H", record[20:22])[0] for record in records], "instrument bag")
    _check_ascending([struct.unpack("<H", bag[:2])[0] for bag in bags], "instrument generator")
    instruments = []
    for index, record in enumerate(records[:-1]):
        bag = struct.unpack("<H", record[20:22])[0]
        next_bag = struct.unpack("<H", records[index + 1][20:22])[0]
        instruments.append(Instrument(index, fixed_text(record[:20]), _zones(bags, gens, bag, next_bag, GEN_SAMPLE_ID)))
    return instruments


def _samples(shdr: bytes) -> list[Sample]:
    samples = []
    for index, record in enumerate(_records(shdr, 46)[:-1]):
        start, end, loop_start, loop_end, rate = struct.unpack("<5I", record[20:40])
        pitch, correction = record[40], struct.unpack("<b", record[41:42])[0]
        kind = struct.unpack("<H", record[44:46])[0]
        samples.append(Sample(index, fixed_text(record[:20]), start, end, loop_start, loop_end, rate, pitch,
                              correction, kind))
    return samples


def find_preset(font: SoundFont, preset: str | int | None, bank: int | None = None) -> Preset:
    """A preset by program number (and bank), by name (case-insensitive, a part of it), or the first one."""
    if not font.presets:
        raise AudioError("the SoundFont has no presets")
    if preset is None or preset == "":
        candidates = [p for p in font.presets if bank is None or p.bank == bank]
        if not candidates:
            raise AudioError(f"no preset in bank {bank}")
        return candidates[0]
    text = str(preset).strip()
    if text.isdigit():
        number = int(text)
        for item in font.presets:
            if item.program == number and (bank is None or item.bank == bank):
                return item
        raise AudioError(f"no preset {number}" + (f" in bank {bank}" if bank is not None else ""))
    lowered = text.lower()
    exact = [p for p in font.presets if p.name.lower() == lowered]
    partial = exact or [p for p in font.presets if lowered in p.name.lower()]
    if not partial:
        raise AudioError(f"no preset named {text!r}")
    return partial[0]


def preset_samples(font: SoundFont, preset: Preset) -> list[tuple[Zone, Zone, Sample]]:
    """(preset zone, instrument zone, sample) of every sample a preset plays."""
    result = []
    for preset_zone in preset.zones:
        if preset_zone.target is None or preset_zone.target >= len(font.instruments):
            continue
        instrument = font.instruments[preset_zone.target]
        for zone in instrument.zones:
            if zone.target is None or zone.target >= len(font.samples):
                continue
            low = max(zone.key_range[0], preset_zone.key_range[0])
            high = min(zone.key_range[1], preset_zone.key_range[1])
            if low <= high:
                result.append((preset_zone, zone, font.samples[zone.target]))
    return result


def sample_frames(font: SoundFont, sample: Sample, max_frames: int = 10_000_000):
    """The 16-bit PCM of one uncompressed sample as float32 (-1..1)."""
    import numpy as np

    if sample.compressed:
        raise AudioError(f"sample {sample.name} is Ogg-compressed (SF3): FluidSynth plays it")
    frames = min(sample.frames, max_frames)
    offset = font.sample_data_offset + 2 * sample.start
    if sample.start < 0 or 2 * (sample.start + frames) > font.sample_data_size:
        raise AudioError(f"sample {sample.name} points outside the sample data")
    with open(font.path, "rb") as handle:
        handle.seek(offset)
        raw = handle.read(2 * frames)
    return np.frombuffer(raw[:len(raw) // 2 * 2], dtype="<i2").astype(np.float32) / 32768.0
