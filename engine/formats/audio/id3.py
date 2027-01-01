"""
ID3 tags without mutagen: ID3v2.2 / 2.3 / 2.4 (at the start of an MP3, in the id3 chunk of a WAV / AIFF) and ID3v1
(the last 128 bytes of an MP3).

Reading: the tag header (unsynchronisation, extended header, footer), every frame (per-frame unsynchronisation,
data-length indicator, zlib compression; encrypted frames kept as they are but not decoded). Text frames, comments
(COMM), lyrics (USLT), user texts (TXXX) and pictures (APIC / PIC) are decoded; the rest is kept as raw frames.

Writing (build_tag): the frames of the original tag are kept, the edited keys replaced. A 2.3 tag stays 2.3 (UTF-16
text when Latin-1 is not enough), anything else is written as 2.4 (UTF-8); 2.2 frames are mapped to their 2.4 names
(unknown 2.2 frames are dropped and said). No unsynchronisation, no compression, 1 KiB of padding.
"""

from __future__ import annotations

import struct
import zlib
from dataclasses import dataclass, field

from engine.formats.audio import AudioError

HEADER = 10
MAX_TAG_BYTES = 64 * 1024 * 1024
MAX_FRAMES = 4096
PADDING = 1024

GENRES = (
    "Blues", "Classic Rock", "Country", "Dance", "Disco", "Funk", "Grunge", "Hip-Hop", "Jazz", "Metal", "New Age",
    "Oldies", "Other", "Pop", "R&B", "Rap", "Reggae", "Rock", "Techno", "Industrial", "Alternative", "Ska",
    "Death Metal", "Pranks", "Soundtrack", "Euro-Techno", "Ambient", "Trip-Hop", "Vocal", "Jazz+Funk", "Fusion",
    "Trance", "Classical", "Instrumental", "Acid", "House", "Game", "Sound Clip", "Gospel", "Noise", "AlternRock",
    "Bass", "Soul", "Punk", "Space", "Meditative", "Instrumental Pop", "Instrumental Rock", "Ethnic", "Gothic",
    "Darkwave", "Techno-Industrial", "Electronic", "Pop-Folk", "Eurodance", "Dream", "Southern Rock", "Comedy",
    "Cult", "Gangsta", "Top 40", "Christian Rap", "Pop/Funk", "Jungle", "Native American", "Cabaret", "New Wave",
    "Psychadelic", "Rave", "Showtunes", "Trailer", "Lo-Fi", "Tribal", "Acid Punk", "Acid Jazz", "Polka", "Retro",
    "Musical", "Rock & Roll", "Hard Rock")

# Common keys (engine/formats/audio/tags.py) <-> ID3v2.3 / 2.4 frame ids
TEXT_FRAMES = {"title": "TIT2", "artist": "TPE1", "album": "TALB", "albumartist": "TPE2", "genre": "TCON",
               "tracknumber": "TRCK", "discnumber": "TPOS", "composer": "TCOM"}
V22_TO_V24 = {"TT1": "TIT1", "TT2": "TIT2", "TT3": "TIT3", "TP1": "TPE1", "TP2": "TPE2", "TP3": "TPE3", "TP4": "TPE4",
              "TAL": "TALB", "TYE": "TDRC", "TCO": "TCON", "TRK": "TRCK", "TPA": "TPOS", "TCM": "TCOM", "TXT": "TEXT",
              "TEN": "TENC", "TBP": "TBPM", "TCR": "TCOP", "TPB": "TPUB", "TSS": "TSSE", "TLA": "TLAN", "TXX": "TXXX",
              "COM": "COMM", "ULT": "USLT", "PIC": "APIC", "WXX": "WXXX", "TRC": "TSRC", "TOA": "TOPE",
              "TOT": "TOAL"}
COVER_TYPES = (0, 3)                 # a new cover replaces the front cover and an untyped ("other") picture
PIC_TYPES = {0: "other", 1: "file icon", 2: "other icon", 3: "front cover", 4: "back cover", 5: "leaflet",
             6: "media", 7: "lead artist", 8: "artist", 9: "conductor", 10: "band", 11: "composer", 12: "lyricist",
             13: "recording location", 14: "during recording", 15: "during performance", 16: "video capture",
             17: "a bright coloured fish", 18: "illustration", 19: "band logo", 20: "publisher logo"}


@dataclass
class Frame:
    id: str
    data: bytes                      # payload, without unsynchronisation / compression / data-length indicator
    encrypted: bool = False
    # Frame flags written back: only an encrypted frame keeps its own (its data is then the payload exactly as stored,
    # method / group bytes included: it cannot be decoded, so it is copied as it is or it would be corrupted)
    flags: int = 0


@dataclass
class Picture:
    mime: str
    type: int
    description: str
    data: bytes


@dataclass
class Id3Tag:
    version: int                     # 2, 3 or 4
    revision: int
    size: int                        # whole tag in the file, header and footer included
    frames: list[Frame] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


def syncsafe(raw: bytes) -> int:
    return (raw[0] & 0x7F) << 21 | (raw[1] & 0x7F) << 14 | (raw[2] & 0x7F) << 7 | (raw[3] & 0x7F)


def to_syncsafe(value: int) -> bytes:
    if value >= 1 << 28:
        raise AudioError("ID3 tag too large")
    return bytes(((value >> 21) & 0x7F, (value >> 14) & 0x7F, (value >> 7) & 0x7F, value & 0x7F))


def unsynchronise_decode(data: bytes) -> bytes:
    return data.replace(b"\xff\x00", b"\xff")


def tag_size_at(head: bytes) -> int:
    """Size of an ID3v2 tag starting at head (0 when there is none), header and footer included."""
    if len(head) < HEADER or head[:3] != b"ID3" or head[3] == 0xFF or any(b & 0x80 for b in head[6:10]):
        return 0
    size = HEADER + syncsafe(head[6:10])
    if head[3] == 4 and head[5] & 0x10:
        size += HEADER                                          # footer
    return size


def parse_tag(data: bytes) -> Id3Tag:
    """An ID3v2 tag (data starts with 'ID3' and holds at least the whole tag)."""
    size = tag_size_at(data)
    if not size:
        raise AudioError("no ID3v2 tag")
    if size > MAX_TAG_BYTES:
        raise AudioError(f"ID3 tag of {size} bytes is over the limit")
    version, revision, flags = data[3], data[4], data[5]
    if version not in (2, 3, 4):
        raise AudioError(f"unknown ID3v2.{version} tag")
    body = data[HEADER:HEADER + syncsafe(data[6:10])]
    tag = Id3Tag(version, revision, size)
    if flags & 0x80 and version < 4:
        body = unsynchronise_decode(body)
    if flags & 0x40 and version == 3 and len(body) >= 4:
        body = body[4 + struct.unpack(">I", body[:4])[0]:]
    elif flags & 0x40 and version == 4 and len(body) >= 4:
        body = body[syncsafe(body[:4]):]
    if version == 2 and flags & 0x40:
        tag.notes.append("compressed ID3v2.2 tag: frames not read")
        return tag
    position = 0
    id_size, header_size = (3, 6) if version == 2 else (4, 10)
    while position + header_size <= len(body) and len(tag.frames) < MAX_FRAMES:
        frame_id = body[position:position + id_size]
        if not frame_id.strip(b"\0") or not all(48 <= b <= 57 or 65 <= b <= 90 for b in frame_id):
            break                                               # padding (or garbage): the end of the frames
        if version == 2:
            length = int.from_bytes(body[position + 3:position + 6], "big")
            frame_flags = 0
        elif version == 3:
            length = struct.unpack(">I", body[position + 4:position + 8])[0]
            frame_flags = struct.unpack(">H", body[position + 8:position + 10])[0]
        else:
            length = syncsafe(body[position + 4:position + 8])
            frame_flags = struct.unpack(">H", body[position + 8:position + 10])[0]
        start = position + header_size
        if start + length > len(body):
            tag.notes.append(f"frame {frame_id.decode('latin-1')} truncated")
            break
        payload = body[start:start + length]
        position = start + length
        frame = _frame_payload(frame_id.decode("latin-1"), payload, frame_flags, version, tag.notes)
        if frame is not None:
            tag.frames.append(frame)
    return tag


def _frame_payload(frame_id: str, payload: bytes, flags: int, version: int, notes: list[str]) -> Frame | None:
    stored = payload
    if version == 3:
        compressed, encrypted, grouped = bool(flags & 0x80), bool(flags & 0x40), bool(flags & 0x20)
        if compressed:
            payload = payload[4:]                               # decompressed size
        if encrypted:
            payload = payload[1:]
        if grouped:
            payload = payload[1:]
    elif version == 4:
        grouped, compressed, encrypted = bool(flags & 0x40), bool(flags & 0x08), bool(flags & 0x04)
        unsync, length_indicator = bool(flags & 0x02), bool(flags & 0x01)
        if grouped:
            payload = payload[1:]
        if encrypted:
            payload = payload[1:]
        if length_indicator:
            payload = payload[4:]
        if unsync:
            payload = unsynchronise_decode(payload)
    else:
        compressed = encrypted = False
    if encrypted:
        notes.append(f"encrypted frame {frame_id} kept but not read")
        return Frame(frame_id, stored, encrypted=True, flags=flags)
    if compressed:
        try:
            payload = zlib.decompressobj().decompress(payload, MAX_TAG_BYTES)
        except zlib.error:
            notes.append(f"compressed frame {frame_id} not readable")
            return None
    return Frame(frame_id, payload)


# ---------------------------------------------------------------------------
# Frame contents
# ---------------------------------------------------------------------------

ENCODINGS = {0: "latin-1", 1: "utf-16", 2: "utf-16-be", 3: "utf-8"}


def _terminator(encoding: int) -> bytes:
    return b"\0\0" if encoding in (1, 2) else b"\0"


def _split_terminated(data: bytes, encoding: int) -> tuple[bytes, bytes]:
    """(text up to the terminator, the rest) — UTF-16 terminators are looked for on even offsets."""
    term = _terminator(encoding)
    if len(term) == 1:
        index = data.find(term)
        return (data, b"") if index < 0 else (data[:index], data[index + 1:])
    for index in range(0, len(data) - 1, 2):
        if data[index:index + 2] == term:
            return data[:index], data[index + 2:]
    return data, b""


def decode_text(raw: bytes, encoding: int) -> str:
    name = ENCODINGS.get(encoding, "latin-1")
    if name == "utf-16" and raw[:2] not in (b"\xff\xfe", b"\xfe\xff"):
        name = "utf-16-le"
    return raw.decode(name, "replace")


def text_values(frame: Frame) -> list[str]:
    """The values of a text frame (T***): several values are separated by NUL (2.4) or '/' kept as written (2.3)."""
    if not frame.data:
        return []
    encoding = frame.data[0]
    text = decode_text(frame.data[1:], encoding)
    return [part for part in text.replace("﻿", "").split("\0") if part]


def comment_value(frame: Frame) -> tuple[str, str, str]:
    """(language, description, text) of a COMM / USLT frame."""
    if len(frame.data) < 4:
        return "", "", ""
    encoding, language = frame.data[0], frame.data[1:4].decode("latin-1", "replace")
    description, text = _split_terminated(frame.data[4:], encoding)
    return language, decode_text(description, encoding).strip("\0﻿"), \
        decode_text(text, encoding).strip("\0").replace("﻿", "")


def txxx_value(frame: Frame) -> tuple[str, str]:
    if not frame.data:
        return "", ""
    encoding = frame.data[0]
    description, text = _split_terminated(frame.data[1:], encoding)
    return decode_text(description, encoding).strip("\0﻿"), decode_text(text, encoding).strip("\0﻿")


def picture_value(frame: Frame, version: int) -> Picture | None:
    data = frame.data
    if len(data) < 6:
        return None
    encoding = data[0]
    if version == 2:
        fmt = data[1:4].decode("latin-1", "replace").upper()
        mime = {"JPG": "image/jpeg", "PNG": "image/png"}.get(fmt, f"image/{fmt.lower()}")
        kind, rest = data[4], data[5:]
    else:
        end = data.find(b"\0", 1)
        if end < 0:
            return None
        mime = data[1:end].decode("latin-1", "replace") or "image/"
        if "/" not in mime:
            mime = f"image/{mime.lower()}"
        kind, rest = data[end + 1], data[end + 2:]
    description, image = _split_terminated(rest, encoding)
    return Picture(mime, kind, decode_text(description, encoding).strip("\0﻿"), image)


def frame_key(frame_id: str, version: int) -> str:
    """The 2.4 name of a frame (2.2 three-letter ids mapped)."""
    return V22_TO_V24.get(frame_id, frame_id) if version == 2 else frame_id


def genre_name(value: str) -> str:
    """'(13)', '13' and '(13)Pop' -> 'Pop'; other text as it is."""
    text = value.strip()
    if text.startswith("(") and ")" in text:
        number, rest = text[1:text.index(")")], text[text.index(")") + 1:]
        if rest:
            return rest
        text = number
    if text.isdigit() and int(text) < len(GENRES):
        return GENRES[int(text)]
    return {"RX": "Remix", "CR": "Cover"}.get(text, value)


def common_tags(tag: Id3Tag) -> tuple[dict[str, list[str]], list[Picture]]:
    """The common keys (title, artist, album... comment, lyrics) and the pictures of a tag; other text frames by id."""
    values: dict[str, list[str]] = {}
    pictures: list[Picture] = []
    reverse = {frame: key for key, frame in TEXT_FRAMES.items()}
    for frame in tag.frames:
        if frame.encrypted:
            continue
        name = frame_key(frame.id, tag.version)
        if name in ("TDRC", "TYER", "TDAT", "TORY", "TDOR"):
            if name in ("TDRC", "TYER") and "date" not in values:
                values["date"] = text_values(frame)[:1]
            continue
        if name in reverse:
            texts = text_values(frame)
            if name == "TCON":
                texts = [genre_name(text) for text in texts]
            values.setdefault(reverse[name], []).extend(texts)
        elif name == "COMM":
            _language, description, text = comment_value(frame)
            if not description and text:
                values.setdefault("comment", []).append(text)
        elif name == "USLT":
            text = comment_value(frame)[2]
            if text:
                values.setdefault("lyrics", []).append(text)
        elif name == "TXXX":
            description, text = txxx_value(frame)
            if description and text:
                values.setdefault(f"TXXX:{description}", []).append(text)
        elif name == "APIC":
            picture = picture_value(frame, tag.version)
            if picture is not None:
                pictures.append(picture)
        elif name.startswith("T") and name not in reverse:
            texts = text_values(frame)
            if texts:
                values.setdefault(name, []).extend(texts)
    return {key: items for key, items in values.items() if items}, pictures


# ---------------------------------------------------------------------------
# Writing
# ---------------------------------------------------------------------------

def _encode_text(text: str, version: int) -> tuple[int, bytes]:
    if version == 4:
        return 3, text.encode("utf-8")
    try:
        return 0, text.encode("latin-1")
    except UnicodeEncodeError:
        return 1, text.encode("utf-16")                         # with a BOM


def text_frame(frame_id: str, values: list[str], version: int) -> Frame:
    joined = "\0".join(values) if version == 4 else "/".join(values)
    encoding, raw = _encode_text(joined, version)
    return Frame(frame_id, bytes([encoding]) + raw)


def comment_frame(frame_id: str, text: str, version: int, description: str = "", language: str = "eng") -> Frame:
    encoding, raw = _encode_text(text, version)
    if encoding == 1:
        desc = description.encode("utf-16")
    elif encoding == 3:
        desc = description.encode("utf-8")
    else:
        desc = description.encode("latin-1", "replace")
    return Frame(frame_id, bytes([encoding]) + language.encode("latin-1")[:3].ljust(3, b"X") + desc +
                 _terminator(encoding) + raw)


def picture_frame(picture: Picture) -> Frame:
    description = picture.description.encode("latin-1", "replace")
    return Frame("APIC", b"\0" + picture.mime.encode("latin-1", "replace") + b"\0" + bytes([picture.type & 0xFF]) +
                 description + b"\0" + picture.data)


def edit_frames(tag: Id3Tag | None, changes: dict[str, list[str] | None], cover: Picture | None,
                remove_cover: bool) -> tuple[list[Frame], int, list[str]]:
    """
    The frames of the new tag: the original ones (2.2 ids mapped to 2.4) with the changed keys replaced.
    changes: common key -> values ([] or None = remove the key). Returns (frames, version, notes).
    """
    version = 3 if tag is not None and tag.version == 3 else 4
    notes: list[str] = []
    frames: list[Frame] = []
    for frame in tag.frames if tag is not None else []:
        name = frame_key(frame.id, tag.version)
        if tag.version == 2:
            if name == frame.id:
                notes.append(f"ID3v2.2 frame {frame.id} dropped (no ID3v2.4 equivalent)")
                continue
            if name == "APIC":
                picture = picture_value(frame, 2)
                if picture is None:
                    continue
                frame = picture_frame(picture)
            elif name == "TDRC" and version == 3:
                name = "TYER"
            frame = Frame(name, frame.data, frame.encrypted)
        frames.append(frame)

    def drop(predicate) -> None:
        frames[:] = [f for f in frames if not predicate(f)]

    for key, values in changes.items():
        values = [str(v) for v in (values or []) if str(v) != ""]
        if key in TEXT_FRAMES:
            drop(lambda f, fid=TEXT_FRAMES[key]: f.id == fid)
            if values:
                frames.append(text_frame(TEXT_FRAMES[key], values, version))
        elif key == "date":
            drop(lambda f: f.id in ("TDRC", "TYER", "TDAT", "TIME"))
            if values:
                frames.append(text_frame("TDRC" if version == 4 else "TYER",
                                         [values[0] if version == 4 else values[0][:4]], version))
        elif key == "comment":
            drop(lambda f: f.id == "COMM" and not f.encrypted and not comment_value(f)[1])
            for value in values[:1]:
                frames.append(comment_frame("COMM", value, version))
        elif key == "lyrics":
            drop(lambda f: f.id == "USLT")
            for value in values[:1]:
                frames.append(comment_frame("USLT", value, version))
        else:
            raise AudioError(f"unknown tag {key!r}")
    if remove_cover or cover is not None:
        drop(lambda f: f.id == "APIC" and (remove_cover or
                                          (picture_value(f, version) or Picture("", 3, "", b"")).type in COVER_TYPES))
    if cover is not None:
        frames.append(picture_frame(cover))
    return frames, version, notes


def build_tag(frames: list[Frame], version: int, padding: int = PADDING) -> bytes:
    """An ID3v2.3 / 2.4 tag of the frames (no unsynchronisation, no extended header)."""
    body = bytearray()
    for frame in frames:
        if len(frame.id) != 4:
            continue
        size = to_syncsafe(len(frame.data)) if version == 4 else struct.pack(">I", len(frame.data))
        body += frame.id.encode("latin-1") + size + (frame.flags & 0xFFFF).to_bytes(2, "big") + frame.data
    body += b"\0" * padding
    return b"ID3" + bytes([version, 0, 0]) + to_syncsafe(len(body)) + bytes(body)


# ---------------------------------------------------------------------------
# ID3v1
# ---------------------------------------------------------------------------

def parse_v1(tail: bytes) -> dict[str, list[str]]:
    """The fields of an ID3v1 / v1.1 tag (tail = the last 128 bytes); {} when there is none."""
    if len(tail) != 128 or tail[:3] != b"TAG":
        return {}

    def field_text(raw: bytes) -> str:
        return raw.split(b"\0", 1)[0].decode("latin-1", "replace").strip()

    values = {"title": field_text(tail[3:33]), "artist": field_text(tail[33:63]), "album": field_text(tail[63:93]),
              "date": field_text(tail[93:97])}
    comment = tail[97:127]
    if comment[28] == 0 and comment[29]:
        values["tracknumber"] = str(comment[29])
        comment = comment[:28]
    values["comment"] = field_text(comment)
    if tail[127] < len(GENRES):
        values["genre"] = GENRES[tail[127]]
    return {key: [value] for key, value in values.items() if value}


def build_v1(values: dict[str, list[str]], old: bytes = b"") -> bytes:
    """An ID3v1.1 tag of the common keys (truncated to the fixed fields, Latin-1)."""

    def field_bytes(key: str, size: int) -> bytes:
        text = (values.get(key) or [""])[0]
        return text.encode("latin-1", "replace")[:size].ljust(size, b"\0")

    track = (values.get("tracknumber") or [""])[0].split("/")[0].strip()
    genre = (values.get("genre") or [""])[0]
    genre_byte = GENRES.index(genre) if genre in GENRES else (old[127] if len(old) == 128 else 255)
    comment = field_bytes("comment", 28) + b"\0" + bytes([int(track) if track.isdigit() and int(track) < 256 else 0])
    return b"TAG" + field_bytes("title", 30) + field_bytes("artist", 30) + field_bytes("album", 30) + \
        field_bytes("date", 4) + comment + bytes([genre_byte])
