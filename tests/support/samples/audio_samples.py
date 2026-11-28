"""
Synthetic audio files for the I47 / I51 tests, built byte by byte (no ffmpeg, no mutagen needed): MP3 frames with an
ID3v2.3 tag and an ID3v1 tag, FLAC, Ogg Vorbis, Ogg Opus, WAV (with LIST/INFO), AIFF, tracker modules (MOD, XM, S3M,
IT), playlists and cue sheets, a PNG cover.
"""

from __future__ import annotations

import struct
import wave
import zlib
from pathlib import Path

import numpy as np


def png_bytes(width: int = 8, height: int = 6) -> bytes:
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)

    rows = b"".join(b"\0" + b"\xff\x00\x00" * width for _ in range(height))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)) +
            chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))


def id3v23(frames: dict[str, str]) -> bytes:
    body = b""
    for frame_id, text in frames.items():
        payload = b"\0" + text.encode("latin-1")
        body += frame_id.encode() + struct.pack(">I", len(payload)) + b"\0\0" + payload
    body += b"\0" * 64
    size = len(body)
    synch = bytes(((size >> 21) & 0x7F, (size >> 14) & 0x7F, (size >> 7) & 0x7F, size & 0x7F))
    return b"ID3\x03\x00\x00" + synch + body


def id3v1(title: str, artist: str, track: int = 5, genre: int = 17) -> bytes:
    def field(text: str, size: int) -> bytes:
        return text.encode("latin-1")[:size].ljust(size, b"\0")

    return b"TAG" + field(title, 30) + field(artist, 30) + field("Old Album", 30) + b"1987" + field("", 28) + \
        b"\0" + bytes([track]) + bytes([genre])


def mp3_file(path: Path, frames: int = 40, v1: bool = True) -> Path:
    header = struct.pack(">I", 0xFFFB9064)               # MPEG-1 layer 3, 128 kbit/s, 44.1 kHz, joint stereo
    frame = header + b"\0" * (417 - 4)
    data = id3v23({"TIT2": "Sine", "TPE1": "Tester", "TALB": "Album", "TCON": "(17)", "TRCK": "2/9",
                   "TYER": "2001"}) + frame * frames
    if v1:
        data += id3v1("Sine v1", "Tester v1")
    path.write_bytes(data)
    return path


def vorbis_comment_bytes(fields: list[tuple[str, str]], vendor: str = "test") -> bytes:
    out = struct.pack("<I", len(vendor)) + vendor.encode() + struct.pack("<I", len(fields))
    for key, value in fields:
        raw = f"{key}={value}".encode()
        out += struct.pack("<I", len(raw)) + raw
    return out


def flac_file(path: Path, seconds: float = 2.0, rate: int = 44100) -> Path:
    total = int(seconds * rate)
    packed = (rate << 44) | ((2 - 1) << 41) | ((16 - 1) << 36) | total
    info = struct.pack(">HH", 4096, 4096) + b"\0\0\0" + b"\0\0\0" + packed.to_bytes(8, "big") + b"\0" * 16
    comment = vorbis_comment_bytes([("TITLE", "Flac Song"), ("ARTIST", "Flacker"), ("DATE", "2010")])
    data = b"fLaC" + bytes([0]) + len(info).to_bytes(3, "big") + info
    data += bytes([0x80 | 4]) + len(comment).to_bytes(3, "big") + comment
    data += b"\xff\xf8" + b"\x55" * 2000                  # stands for the audio frames (copied byte for byte)
    path.write_bytes(data)
    return path


def ogg_file(path: Path, codec: str = "vorbis", seconds: float = 2.0) -> Path:
    from engine.formats.audio.ogg import _paginate, build_page

    serial = 0x1234
    fields = [("TITLE", "Ogg Song"), ("ARTIST", "Ogger")]
    if codec == "vorbis":
        first = b"\x01vorbis" + struct.pack("<IBIiiiB", 0, 2, 44100, 0, 112000, 0, 0xB8) + b"\x01"
        headers = [b"\x03vorbis" + vorbis_comment_bytes(fields) + b"\x01", b"\x05vorbis" + b"\x42" * 300]
        granule = int(seconds * 44100)
    else:
        first = b"OpusHead" + struct.pack("<BBHIhB", 1, 2, 312, 48000, 0, 0)
        headers = [b"OpusTags" + vorbis_comment_bytes(fields)]
        granule = int(seconds * 48000) + 312
    data = build_page(2, 0, serial, 0, bytes([len(first)]), first)
    pages = _paginate(headers, serial, 1)
    data += b"".join(pages)
    sequence = 1 + len(pages)
    for index in range(3):
        last = index == 2
        audio = bytes([index]) * 200
        data += build_page(4 if last else 0, granule * (index + 1) // 3, serial, sequence + index, bytes([200]), audio)
    path.write_bytes(data)
    return path


def wav_file(path: Path, seconds: float = 1.0, rate: int = 8000, frequency: float = 440.0, info: bool = True) -> Path:
    t = np.arange(int(seconds * rate)) / rate
    samples = (0.5 * np.sin(2 * np.pi * frequency * t) * 32767).astype("<i2")
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes(samples.tobytes())
    if info:
        data = bytearray(path.read_bytes())
        entries = b""
        for key, value in ((b"INAM", b"Wave Title\0"), (b"IART", b"Waver\0\0")):
            entries += key + struct.pack("<I", len(value)) + value + (b"\0" if len(value) & 1 else b"")
        listing = b"LIST" + struct.pack("<I", 4 + len(entries)) + b"INFO" + entries
        data += listing
        struct.pack_into("<I", data, 4, len(data) - 8)
        path.write_bytes(bytes(data))
    return path


def aiff_file(path: Path, seconds: float = 1.0, rate: int = 8000) -> Path:
    from engine.formats.audio.binary import to_extended80

    frames = int(seconds * rate)
    t = np.arange(frames) / rate
    samples = (0.25 * np.sin(2 * np.pi * 220 * t) * 32767).astype(">i2").tobytes()
    comm = struct.pack(">hIh", 1, frames, 16) + to_extended80(rate)
    name = b"Aiff Name"
    chunks = (b"COMM" + struct.pack(">I", len(comm)) + comm +
              b"NAME" + struct.pack(">I", len(name)) + name + b"\0" +
              b"SSND" + struct.pack(">I", len(samples) + 8) + b"\0" * 8 + samples)
    path.write_bytes(b"FORM" + struct.pack(">I", len(chunks) + 4) + b"AIFF" + chunks)
    return path


# ---------------------------------------------------------------------------
# Tracker modules
# ---------------------------------------------------------------------------

def mod_file(path: Path, loop: bool = False) -> Path:
    """ProTracker M.K.: 2 patterns, orders [0, 1]; pattern 1 breaks at row 31 (or jumps back to order 0)."""
    data = bytearray(b"Test Module".ljust(20, b"\0"))
    for number in range(31):
        name = b"Hello world" if number == 0 else (b"greetings" if number == 1 else b"")
        length = 1000 if number == 0 else 0
        data += name.ljust(22, b"\0") + struct.pack(">HBBHH", length, 0, 64, 0, 1)
    data += bytes([2, 127]) + bytes([0, 1] + [0] * 126) + b"M.K."
    for pattern in range(2):
        for row in range(64):
            for channel in range(4):
                cell = b"\0\0\0\0"
                if row == 0 and channel == 0:
                    cell = bytes([0x01, 0xAC, 0x10, 0x00])          # sample 1, period 428 (C-2)
                if pattern == 1 and row == 31 and channel == 1:
                    cell = bytes([0, 0, 0x0B, 0x00]) if loop else bytes([0, 0, 0x0D, 0x00])
                data += cell
    data += b"\0" * 2000
    path.write_bytes(bytes(data))
    return path


def xm_file(path: Path) -> Path:
    channels, rows = 2, 32
    header = (b"Extended Module: " + b"XM Song".ljust(20, b"\0") + b"\x1a" + b"FastTracker v2.00".ljust(20, b"\0") +
              struct.pack("<H", 0x0104) + struct.pack("<I", 276) +
              struct.pack("<8H", 1, 0, channels, 1, 1, 1, 6, 125) + bytes([0] + [0] * 255))
    packed = b""
    for row in range(rows):
        for channel in range(channels):
            if row == 0 and channel == 0:
                packed += bytes([49, 1, 0, 0x0F, 3])                 # C-4, instrument 1, speed 3
            else:
                packed += b"\x80"
    pattern = struct.pack("<IBHH", 9, 0, rows, len(packed)) + packed
    instrument = struct.pack("<I", 263) + b"Lead".ljust(22, b"\0") + b"\0" + struct.pack("<H", 1) + struct.pack("<I", 40)
    instrument = instrument.ljust(263, b"\0")
    sample = struct.pack("<IIIBbBBBB", 100, 0, 0, 64, 0, 0x10, 128, 0, 0) + b"lead sample".ljust(22, b"\0")
    path.write_bytes(header + pattern + instrument + sample + b"\0" * 100)
    return path


def s3m_file(path: Path) -> Path:
    header = bytearray(b"S3M Song".ljust(28, b"\0") + b"\x1a\x10\0\0")
    header += struct.pack("<5H", 2, 1, 1, 0, 0x1320) + struct.pack("<H", 2) + b"SCRM"
    header += bytes([64, 4, 150, 0xB0, 16, 0]) + b"\0" * 8 + b"\0\0"
    header += bytes([0, 1, 2, 3] + [255] * 28)
    assert len(header) == 96
    header += bytes([0, 255])                                 # orders
    instrument_offset = 112                                  # paragraph 7
    pattern_offset = 192                                     # paragraph 12
    header += struct.pack("<H", instrument_offset // 16) + struct.pack("<H", pattern_offset // 16)
    data = bytearray(header.ljust(instrument_offset, b"\0"))
    record = (b"\x01" + b"PIANO.SMP".ljust(12, b"\0") + b"\0\0\0" + struct.pack("<III", 1000, 0, 0) +
              bytes([64, 0, 0, 0]) + struct.pack("<I", 8363) + b"\0" * 12 + b"Grand piano".ljust(28, b"\0") + b"SCRS")
    data += record
    data = data.ljust(pattern_offset, b"\0")
    body = bytes([32 | 128, 0x40, 1, 1, 3, 0]) + b"\0" * 63            # row 0: note, instrument, A03; 63 empty rows
    data += struct.pack("<H", len(body) + 2) + body
    path.write_bytes(bytes(data))
    return path


def it_file(path: Path) -> Path:
    header = bytearray(b"IMPM" + b"IT Song".ljust(26, b"\0") + b"\x04\x10")
    header += struct.pack("<8H", 2, 0, 1, 1, 0x0214, 0x0200, 1 | 8, 1)
    message = b"Hello from the\rIT message"
    header += bytes([128, 48, 6, 125, 128, 0])
    message_offset_position = len(header) + 2
    header += struct.pack("<HI", len(message), 0) + b"\0" * 4
    header += bytes([32] * 4 + [160] * 60) + bytes([64] * 64)
    assert len(header) == 192
    header += bytes([0, 255])
    sample_offset = len(header) + 8
    pattern_offset = sample_offset + 80
    header += struct.pack("<I", sample_offset) + struct.pack("<I", pattern_offset)
    sample = (b"IMPS" + b"bass.wav".ljust(12, b"\0") + b"\0" + bytes([64, 1 | 2 | 16, 64]) + b"Bass".ljust(26, b"\0") +
              bytes([1, 32]) + struct.pack("<4I", 500, 0, 500, 8363)).ljust(80, b"\0")
    body = bytes([0x81, 1 | 8, 60, 1, 4, 0]) + b"\0" * 63      # row 0: channel 1 note C-5, A04; 63 empty rows
    pattern = struct.pack("<HH4x", len(body), 64) + body
    data = bytearray(header + sample + pattern)
    struct.pack_into("<I", data, message_offset_position, len(data))
    data += message + b"\0"
    path.write_bytes(bytes(data))
    return path


# ---------------------------------------------------------------------------
# Instruments (I51)
# ---------------------------------------------------------------------------

def _riff_chunk(kind: bytes, payload: bytes) -> bytes:
    return kind + struct.pack("<I", len(payload)) + payload + (b"\0" if len(payload) & 1 else b"")


def soundfont_file(path: Path, compressed: bool = False) -> Path:
    """A SoundFont 2 with one looped sine sample, one instrument, a melodic preset (0:0) and a drum preset (128:0)."""
    rate, frames = 22050, 2205
    t = np.arange(frames) / rate
    pcm = (0.6 * np.sin(2 * np.pi * 440 * t) * 32767).astype("<i2").tobytes() + b"\0" * 92
    info = _riff_chunk(b"ifil", struct.pack("<HH", 2, 4)) + _riff_chunk(b"isng", b"EMU8000\0") + \
        _riff_chunk(b"INAM", b"Test Font\0") + _riff_chunk(b"IENG", b"Tester\0\0")
    sdta = _riff_chunk(b"smpl", pcm)

    def name(text: str) -> bytes:
        return text.encode().ljust(20, b"\0")

    phdr = (name("Sine Lead") + struct.pack("<HHHIII", 0, 0, 0, 0, 0, 0) +
            name("Kit") + struct.pack("<HHHIII", 0, 128, 1, 0, 0, 0) +
            name("EOP") + struct.pack("<HHHIII", 0, 0, 2, 0, 0, 0))
    pbag = struct.pack("<HH", 0, 0) + struct.pack("<HH", 1, 0) + struct.pack("<HH", 2, 0)
    pmod = b"\0" * 10
    pgen = struct.pack("<Hh", 41, 0) + struct.pack("<Hh", 41, 0) + struct.pack("<Hh", 0, 0)
    inst = name("Sine Inst") + struct.pack("<H", 0) + name("EOI") + struct.pack("<H", 1)
    ibag = struct.pack("<HH", 0, 0) + struct.pack("<HH", 3, 0)
    imod = b"\0" * 10
    igen = (struct.pack("<HBB", 43, 0, 127) + struct.pack("<Hh", 54, 1) + struct.pack("<HH", 53, 0) +
            struct.pack("<Hh", 0, 0))
    kind = 0x11 if compressed else 1
    shdr = (name("sine A4") + struct.pack("<5IBbHH", 0, frames, 100, 2000, rate, 69, 0, 0, kind) +
            name("EOS") + struct.pack("<5IBbHH", 0, 0, 0, 0, 0, 0, 0, 0, 0))
    pdta = b"".join(_riff_chunk(k, v) for k, v in ((b"phdr", phdr), (b"pbag", pbag), (b"pmod", pmod),
                                                   (b"pgen", pgen), (b"inst", inst), (b"ibag", ibag),
                                                   (b"imod", imod), (b"igen", igen), (b"shdr", shdr)))
    body = b"sfbk" + _riff_chunk(b"LIST", b"INFO" + info) + _riff_chunk(b"LIST", b"sdta" + sdta) + \
        _riff_chunk(b"LIST", b"pdta" + pdta)
    path.write_bytes(b"RIFF" + struct.pack("<I", len(body)) + body)
    return path


def sfz_folder(folder: Path) -> Path:
    """An SFZ instrument with two WAV samples, a #define, an #include, a missing sample."""
    samples_dir = folder / "samples"
    samples_dir.mkdir(parents=True, exist_ok=True)
    wav_file(samples_dir / "low.wav", seconds=0.5, rate=22050, frequency=220.0, info=False)
    wav_file(samples_dir / "high.wav", seconds=0.5, rate=22050, frequency=880.0, info=False)
    (folder / "extra.sfz").write_text("<region> sample=missing.wav key=90\n")
    sfz = folder / "piano.sfz"
    sfz.write_text("// test instrument\n#define $VEL 100\n<control> default_path=samples/\n"
                   "<global> ampeg_release=0.3\n<group> lovel=1 hivel=$VEL\n"
                   "<region> sample=low.wav lokey=c3 hikey=b3 pitch_keycenter=a2\n"
                   "<region> sample=high.wav lokey=c4 hikey=c6 pitch_keycenter=a4 loop_mode=loop_continuous "
                   "loop_start=100 loop_end=10000\n/* block\ncomment */\n#include \"extra.sfz\"\n"
                   "#include \"../outside.sfz\"\n")
    return sfz
