"""
WAV (RIFF / RF64) and AIFF / AIFC files without mutagen.

WAV: little-endian chunks after "RIFF....WAVE": fmt (format tag, channels, rate, bits; WAVE_FORMAT_EXTENSIBLE's
sub-format), data, LIST/INFO (INAM title, IART artist, IPRD album, ICRD date, IGNR genre, ITRK track, ICMT comment),
and an "id3 " chunk (an ID3v2 tag, what most taggers write). RF64 (> 4 GB WAV) takes its sizes from ds64.
AIFF / AIFC: big-endian chunks after "FORM....AIFF": COMM (channels, frames, bits, 80-bit rate, AIFC compression),
SSND (the samples), NAME / AUTH / ANNO / "(c) " texts and an "ID3 " chunk.

Writing (rebuild): the id3 chunk is replaced (or added), the INFO / NAME / AUTH texts of the edited keys are updated
when the file has them, every other chunk and the samples are copied unchanged, the RIFF / FORM size recomputed.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass, field

from engine.formats.audio import AudioError
from engine.formats.audio.binary import extended80

MAX_CHUNKS = 4096
MAX_TEXT_CHUNK = 1024 * 1024
INFO_KEYS = {b"INAM": "title", b"IART": "artist", b"IPRD": "album", b"ICRD": "date", b"IGNR": "genre",
             b"ITRK": "tracknumber", b"ICMT": "comment", b"IMUS": "composer"}
AIFF_TEXT_KEYS = {b"NAME": "title", b"AUTH": "artist", b"ANNO": "comment"}
WAV_FORMATS = {1: "PCM", 3: "IEEE float", 6: "A-law", 7: "mu-law", 2: "MS ADPCM", 17: "IMA ADPCM", 85: "MP3",
               0x161: "WMA", 0xFFFE: "extensible"}


@dataclass
class Chunk:
    id: bytes
    offset: int                      # of the chunk header
    size: int                        # payload size


@dataclass
class RiffInfo:
    container: str                   # "WAV", "RF64", "AIFF", "AIFC"
    encoding: str                    # "PCM", "IEEE float", "sowt" ...
    channels: int
    sample_rate: float
    bits: int
    frames: int
    data_offset: int                 # first sample byte
    data_size: int
    big_endian: bool
    float_samples: bool
    chunks: list[Chunk] = field(default_factory=list)
    texts: dict[str, list[str]] = field(default_factory=dict)        # INFO / NAME / AUTH as common keys
    id3_chunk: Chunk | None = None

    @property
    def duration_s(self) -> float | None:
        return self.frames / self.sample_rate if self.sample_rate else None


def _chunks(data: bytes, start: int, end: int, big: bool) -> list[Chunk]:
    chunks = []
    position = start
    while position + 8 <= end and len(chunks) < MAX_CHUNKS:
        header = data[position:position + 8]
        if len(header) < 8:
            break
        kind, size = header[:4], struct.unpack(">I" if big else "<I", header[4:])[0]
        chunks.append(Chunk(kind, position, size))
        position += 8 + size + (size & 1)
    return chunks


def _bounded(chunk: Chunk) -> int:
    """Bytes of a metadata chunk read: a chunk over MAX_TEXT_CHUNK (not samples) is skipped."""
    return chunk.size if chunk.size <= MAX_TEXT_CHUNK or chunk.id.lower() == b"id3 " else 0


def parse_riff(head: bytes, file_size: int) -> RiffInfo:
    """head: the file's bytes (bytes, or binary.FileBytes for a large file: only the chunk headers are read)."""
    if head[:4] in (b"RIFF", b"RF64") and head[8:12] == b"WAVE":
        return _parse_wav(head, file_size)
    if head[:4] == b"FORM" and head[8:12] in (b"AIFF", b"AIFC"):
        return _parse_aiff(head, file_size)
    raise AudioError("not a WAV or AIFF file")


def _parse_wav(head: bytes, file_size: int) -> RiffInfo:
    rf64 = head[:4] == b"RF64"
    chunks = _chunks(head, 12, len(head), big=False)
    data_size_64 = None
    fmt = None
    info = RiffInfo("RF64" if rf64 else "WAV", "", 0, 0, 0, 0, 0, 0, False, False, chunks)
    for chunk in chunks:
        payload = head[chunk.offset + 8:chunk.offset + 8 + min(chunk.size, 8)] if chunk.id == b"data" else \
            head[chunk.offset + 8:chunk.offset + 8 + _bounded(chunk)]
        if chunk.id == b"ds64" and len(payload) >= 16:
            data_size_64 = struct.unpack_from("<Q", payload, 8)[0]
        elif chunk.id == b"fmt " and len(payload) >= 16:
            fmt = payload
        elif chunk.id == b"data":
            info.data_offset = chunk.offset + 8
            size = data_size_64 if (rf64 and data_size_64 is not None) else chunk.size
            info.data_size = min(size, max(0, file_size - info.data_offset))
        elif chunk.id == b"LIST" and payload[:4] == b"INFO":
            for sub in _chunks(payload, 4, len(payload), big=False):
                key = INFO_KEYS.get(sub.id)
                text = payload[sub.offset + 8:sub.offset + 8 + sub.size].split(b"\0", 1)[0]
                if key and text.strip():
                    info.texts.setdefault(key, []).append(_text(text))
        elif chunk.id.lower() == b"id3 ":
            info.id3_chunk = chunk
    if fmt is None:
        raise AudioError("WAV file without a fmt chunk")
    tag, channels, rate, _byte_rate, align, bits = struct.unpack_from("<HHIIHH", fmt)
    if tag == 0xFFFE and len(fmt) >= 26:
        tag = struct.unpack_from("<H", fmt, 24)[0]
    info.encoding = WAV_FORMATS.get(tag, f"format 0x{tag:04x}")
    info.channels, info.sample_rate, info.bits = channels, float(rate), bits
    info.float_samples = tag == 3
    if align and info.data_size:
        info.frames = info.data_size // align
    return info


def _text(raw: bytes) -> str:
    try:
        return raw.decode("utf-8").strip()
    except UnicodeDecodeError:
        return raw.decode("latin-1").strip()


def _parse_aiff(head: bytes, file_size: int) -> RiffInfo:
    aifc = head[8:12] == b"AIFC"
    chunks = _chunks(head, 12, len(head), big=True)
    info = RiffInfo("AIFC" if aifc else "AIFF", "PCM", 0, 0, 0, 0, 0, 0, True, False, chunks)
    comm = None
    for chunk in chunks:
        payload = head[chunk.offset + 8:chunk.offset + 16] if chunk.id == b"SSND" else \
            head[chunk.offset + 8:chunk.offset + 8 + _bounded(chunk)]
        if chunk.id == b"COMM" and len(payload) >= 18:
            comm = payload
        elif chunk.id == b"SSND" and len(payload) >= 8:
            offset = struct.unpack_from(">I", payload)[0]
            info.data_offset = chunk.offset + 16 + offset
            info.data_size = max(0, min(chunk.size - 8 - offset, file_size - info.data_offset))
        elif chunk.id in AIFF_TEXT_KEYS and payload.strip(b"\0 "):
            info.texts.setdefault(AIFF_TEXT_KEYS[chunk.id], []).append(_text(payload.split(b"\0", 1)[0]))
        elif chunk.id.upper() == b"ID3 ":
            info.id3_chunk = chunk
    if comm is None:
        raise AudioError("AIFF file without a COMM chunk")
    channels, frames, bits = struct.unpack_from(">hIh", comm)
    info.channels, info.frames, info.bits = channels, frames, bits
    info.sample_rate = extended80(comm[8:18])
    if aifc and len(comm) >= 22:
        compression = comm[18:22]
        info.encoding = compression.decode("latin-1", "replace")
        if compression == b"sowt":
            info.big_endian = False
        elif compression in (b"fl32", b"FL32", b"fl64", b"FL64"):
            info.float_samples = True
            info.bits = 64 if compression.lower() == b"fl64" else 32
        elif compression not in (b"NONE", b"twos"):
            info.encoding = f"compressed ({info.encoding})"
    return info


def rebuild(data: bytes, info: RiffInfo, id3_tag: bytes, texts: dict[str, list[str] | None]) -> bytes:
    """
    The file with the id3 chunk replaced by id3_tag (added before the samples when missing) and the existing INFO /
    NAME / AUTH texts of the changed keys updated (a key set to nothing removes its text).
    """
    if info.container == "RF64":
        raise AudioError("RF64 files are tagged only through mutagen")
    if len(info.chunks) >= MAX_CHUNKS:
        raise AudioError(f"more than {MAX_CHUNKS} chunks: tagged only through mutagen (the rest would be lost)")
    big = info.container in ("AIFF", "AIFC")
    pack = (lambda value: struct.pack(">I", value)) if big else (lambda value: struct.pack("<I", value))
    id3_name = info.id3_chunk.id if info.id3_chunk is not None else (b"ID3 " if big else b"id3 ")

    def chunk_bytes(kind: bytes, payload: bytes) -> bytes:
        return kind + pack(len(payload)) + payload + (b"\0" if len(payload) & 1 else b"")

    chunks, trailer = _whole_chunks(data, info.chunks)
    out = bytearray()
    written_id3 = False
    for chunk in chunks:
        payload = data[chunk.offset + 8:chunk.offset + 8 + chunk.size]
        if chunk.id.lower() == b"id3 ":
            if not written_id3:
                out += chunk_bytes(id3_name, id3_tag)
                written_id3 = True
            continue
        if chunk.id in (b"data", b"SSND") and not written_id3:
            out += chunk_bytes(id3_name, id3_tag)                 # before the samples: readers find it early
            written_id3 = True
        if not big and chunk.id == b"LIST" and payload[:4] == b"INFO":
            payload = _info_list(payload, texts)
        elif big and chunk.id in AIFF_TEXT_KEYS and AIFF_TEXT_KEYS[chunk.id] in texts:
            values = texts[AIFF_TEXT_KEYS[chunk.id]]
            if not values:
                continue
            payload = str(values[0]).encode("latin-1", "replace")
        out += chunk_bytes(chunk.id, payload)
    if not written_id3:
        out += chunk_bytes(id3_name, id3_tag)
    form = b"FORM" if big else b"RIFF"
    return form + pack(len(out) + 4) + data[8:12] + bytes(out) + trailer


def _whole_chunks(data: bytes, chunks: list[Chunk]) -> tuple[list[Chunk], bytes]:
    """
    The chunks to rewrite and the bytes after them, kept as they are after the rebuilt RIFF / FORM: an ID3v1 tag or
    junk some programs append (read as a "chunk" whose size runs past the end) and a few stray bytes. A truncated
    sample chunk (a recording cut short) stays a chunk: its samples are what the file has.
    """
    for index, chunk in enumerate(chunks):
        if chunk.offset + 8 + chunk.size > len(data) and chunk.id not in (b"data", b"SSND"):
            return chunks[:index], bytes(data[chunk.offset:])
    end = 12
    if chunks:
        last = chunks[-1]
        end = last.offset + 8 + last.size + (last.size & 1)
    return chunks, bytes(data[end:]) if end < len(data) else b""


def _info_list(payload: bytes, texts: dict[str, list[str] | None]) -> bytes:
    out = bytearray(b"INFO")
    for sub in _chunks(payload, 4, len(payload), big=False):
        key = INFO_KEYS.get(sub.id)
        raw = payload[sub.offset + 8:sub.offset + 8 + sub.size]
        if key in texts:
            values = texts[key]
            if not values:
                continue
            raw = str(values[0]).encode("utf-8") + b"\0"
        out += sub.id + struct.pack("<I", len(raw)) + raw + (b"\0" if len(raw) & 1 else b"")
    return bytes(out)
