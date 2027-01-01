"""
FLAC metadata without mutagen, and the Vorbis comments shared with Ogg (engine/formats/audio/ogg.py).

A FLAC file is "fLaC" + metadata blocks (STREAMINFO first: sample rate, channels, bits, total samples) + audio
frames. Reading takes STREAMINFO, the VORBIS_COMMENT block (KEY=value pairs, UTF-8) and the PICTURE blocks. Writing
keeps every other block as it is and the audio frames byte for byte, replacing the comment block and (when the cover
changes) the pictures, with 1 KiB of padding. An ID3v2 tag some programs put before "fLaC" is kept out of the result
(it is not part of FLAC) and said.
"""

from __future__ import annotations

import base64
import struct
from dataclasses import dataclass, field

from engine.formats.audio import AudioError
from engine.formats.audio.binary import Reader
from engine.formats.audio.id3 import Picture, tag_size_at

MAX_BLOCK = 16 * 1024 * 1024
MAX_BLOCKS = 1024
MAX_COMMENTS = 10000
PADDING = 1024
STREAMINFO, PADDING_BLOCK, VORBIS_COMMENT, PICTURE_BLOCK = 0, 1, 4, 6

# Common keys -> Vorbis comment fields (the first is written; the others are read too)
VORBIS_KEYS = {"title": ("TITLE",), "artist": ("ARTIST",), "album": ("ALBUM",),
               "albumartist": ("ALBUMARTIST", "ALBUM ARTIST"), "date": ("DATE", "YEAR"), "genre": ("GENRE",),
               "tracknumber": ("TRACKNUMBER",), "discnumber": ("DISCNUMBER",), "composer": ("COMPOSER",),
               "comment": ("COMMENT", "DESCRIPTION"), "lyrics": ("LYRICS", "UNSYNCEDLYRICS")}


@dataclass
class VorbisComment:
    vendor: str = ""
    fields: list[tuple[str, str]] = field(default_factory=list)          # (KEY, value) in file order


@dataclass
class FlacFile:
    sample_rate: int
    channels: int
    bits: int
    total_samples: int
    blocks: list[tuple[int, bytes]]          # (type, data) in order
    audio_offset: int                        # first audio frame
    comment: VorbisComment | None
    pictures: list[Picture]
    notes: list[str]

    @property
    def duration_s(self) -> float | None:
        return self.total_samples / self.sample_rate if self.sample_rate and self.total_samples else None


# ---------------------------------------------------------------------------
# Vorbis comments
# ---------------------------------------------------------------------------

def parse_vorbis_comment(data: bytes) -> VorbisComment:
    reader = Reader(data)
    vendor = reader.take(reader.u32le()).decode("utf-8", "replace")
    count = reader.u32le()
    if count > MAX_COMMENTS:
        raise AudioError(f"{count} comments: over the limit")
    fields = []
    for _ in range(count):
        if reader.remaining() < 4:
            break
        text = reader.take(reader.u32le()).decode("utf-8", "replace")
        if "=" in text:
            key, value = text.split("=", 1)
            fields.append((key.upper(), value))
    return VorbisComment(vendor, fields)


def build_vorbis_comment(comment: VorbisComment) -> bytes:
    vendor = comment.vendor.encode("utf-8")
    out = bytearray(struct.pack("<I", len(vendor)) + vendor + struct.pack("<I", len(comment.fields)))
    for key, value in comment.fields:
        raw = f"{key}={value}".encode("utf-8")
        out += struct.pack("<I", len(raw)) + raw
    return bytes(out)


def vorbis_common(comment: VorbisComment | None) -> dict[str, list[str]]:
    """The common keys of a comment block; other fields by their own name."""
    values: dict[str, list[str]] = {}
    if comment is None:
        return values
    known = {name: key for key, names in VORBIS_KEYS.items() for name in names}
    for name, value in comment.fields:
        if name == "METADATA_BLOCK_PICTURE" or not value:
            continue
        values.setdefault(known.get(name, name), []).append(value)
    return values


def edit_vorbis(comment: VorbisComment | None, changes: dict[str, list[str] | None],
                remove_cover: bool = False, cover: Picture | None = None) -> VorbisComment:
    """A copy with the changed keys replaced (every alias of the key removed); the cover as METADATA_BLOCK_PICTURE."""
    result = VorbisComment(comment.vendor if comment else "CarlEgid", list(comment.fields) if comment else [])
    for key, values in changes.items():
        if key not in VORBIS_KEYS:
            raise AudioError(f"unknown tag {key!r}")
        names = VORBIS_KEYS[key]
        result.fields = [(n, v) for n, v in result.fields if n not in names]
        result.fields += [(names[0], str(v)) for v in (values or []) if str(v) != ""]
    if remove_cover or cover is not None:
        result.fields = [(n, v) for n, v in result.fields if n != "METADATA_BLOCK_PICTURE"]
    if cover is not None:
        result.fields.append(("METADATA_BLOCK_PICTURE", base64.b64encode(build_picture(cover)).decode("ascii")))
    return result


# ---------------------------------------------------------------------------
# Pictures (the FLAC PICTURE block, also base64 in Ogg comments)
# ---------------------------------------------------------------------------

def parse_picture(data: bytes) -> Picture:
    reader = Reader(data)
    kind = reader.u32be()
    mime = reader.take(reader.u32be()).decode("latin-1", "replace")
    description = reader.take(reader.u32be()).decode("utf-8", "replace")
    reader.skip(16)                                              # width, height, depth, colours
    return Picture(mime, kind, description, reader.take(reader.u32be()))


def build_picture(picture: Picture) -> bytes:
    from engine.formats.audio.tags import image_size

    width, height = image_size(picture.data)
    mime, description = picture.mime.encode("latin-1", "replace"), picture.description.encode("utf-8")
    return (struct.pack(">II", picture.type, len(mime)) + mime + struct.pack(">I", len(description)) + description +
            struct.pack(">IIIII", width, height, 24, 0, len(picture.data)) + picture.data)


# ---------------------------------------------------------------------------
# FLAC files
# ---------------------------------------------------------------------------

def parse_flac(data: bytes) -> FlacFile:
    """The metadata of a FLAC file (data = the whole file, or at least every metadata block)."""
    notes: list[str] = []
    start = tag_size_at(data[:10])
    if start:
        notes.append("an ID3v2 tag precedes the FLAC stream (non-standard; not kept by a tag edit)")
    if data[start:start + 4] != b"fLaC":
        raise AudioError("not a FLAC file (no fLaC signature)")
    position = start + 4
    blocks: list[tuple[int, bytes]] = []
    last = False
    while not last:
        if len(blocks) >= MAX_BLOCKS:
            raise AudioError("too many FLAC metadata blocks")
        if position + 4 > len(data):
            raise AudioError("truncated FLAC metadata")
        header = data[position]
        last, kind = bool(header & 0x80), header & 0x7F
        length = int.from_bytes(data[position + 1:position + 4], "big")
        if length > MAX_BLOCK or position + 4 + length > len(data):
            raise AudioError("truncated or oversized FLAC metadata block")
        blocks.append((kind, data[position + 4:position + 4 + length]))
        position += 4 + length
    if not blocks or blocks[0][0] != STREAMINFO or len(blocks[0][1]) < 18:
        raise AudioError("FLAC file without STREAMINFO")
    info = blocks[0][1]
    packed = int.from_bytes(info[10:18], "big")
    rate, channels = packed >> 44, ((packed >> 41) & 7) + 1
    bits, total = ((packed >> 36) & 31) + 1, packed & 0xFFFFFFFFF
    comment = None
    pictures = []
    for kind, block in blocks:
        try:
            if kind == VORBIS_COMMENT and comment is None:
                comment = parse_vorbis_comment(block)
            elif kind == PICTURE_BLOCK:
                pictures.append(parse_picture(block))
        except AudioError as exc:
            notes.append(f"metadata block {kind} not readable: {exc}")
    return FlacFile(rate, channels, bits, total, blocks, position, comment, pictures, notes)


def rebuild_flac(data: bytes, flac: FlacFile, comment: VorbisComment, pictures: list[Picture] | None) -> bytes:
    """The file with a new comment block (and pictures when given), every other block and the audio unchanged."""
    kept = [(k, b) for k, b in flac.blocks
            if k not in (VORBIS_COMMENT, PADDING_BLOCK) and not (pictures is not None and k == PICTURE_BLOCK)]
    new_blocks = [kept[0], (VORBIS_COMMENT, build_vorbis_comment(comment))] + kept[1:]
    if pictures is not None:
        new_blocks += [(PICTURE_BLOCK, build_picture(p)) for p in pictures]
    new_blocks.append((PADDING_BLOCK, b"\0" * PADDING))
    out = bytearray(b"fLaC")
    for index, (kind, block) in enumerate(new_blocks):
        if len(block) >= 1 << 24:
            raise AudioError("FLAC metadata block too large (a cover over 16 MB?)")
        last = 0x80 if index == len(new_blocks) - 1 else 0
        out += bytes([last | kind]) + len(block).to_bytes(3, "big") + block
    return bytes(out) + data[flac.audio_offset:]
