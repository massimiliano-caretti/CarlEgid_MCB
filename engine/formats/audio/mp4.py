"""
MP4 / M4A / M4B audio without mutagen (read only: editing these tags needs mutagen).

The file is a tree of boxes (size, type, children). Only the top-level 'moov' box is read (the audio data in
'mdat' is skipped by seeking): mvhd (duration), the first audio track's sample entry (codec, channels, sample rate)
and the iTunes metadata moov/udta/meta/ilst (title, artist, album... as ©nam / ©ART / ©alb..., trkn, disk, covr).
"""

from __future__ import annotations

import struct
from dataclasses import dataclass, field

from engine.formats.audio import AudioError
from engine.formats.audio.id3 import GENRES, Picture

MAX_MOOV = 64 * 1024 * 1024
MAX_BOXES = 20000
CONTAINERS = {b"moov", b"trak", b"mdia", b"minf", b"stbl", b"udta", b"ilst", b"edts", b"dinf"}
ILST_KEYS = {b"\xa9nam": "title", b"\xa9ART": "artist", b"\xa9alb": "album", b"aART": "albumartist",
             b"\xa9day": "date", b"\xa9gen": "genre", b"\xa9wrt": "composer", b"\xa9cmt": "comment",
             b"\xa9lyr": "lyrics", b"\xa9too": "encoder", b"cprt": "copyright", b"\xa9grp": "grouping"}


@dataclass
class Mp4Info:
    codec: str
    channels: int
    sample_rate: int
    duration_s: float | None
    tags: dict[str, list[str]] = field(default_factory=dict)
    pictures: list[Picture] = field(default_factory=list)
    brand: str = ""


def _boxes(data: bytes, start: int, end: int):
    position = start
    count = 0
    while position + 8 <= end:
        size, kind = struct.unpack_from(">I4s", data, position)
        header = 8
        if size == 1:
            if position + 16 > end:
                break
            size = struct.unpack_from(">Q", data, position + 8)[0]
            header = 16
        elif size == 0:
            size = end - position
        if size < header or position + size > end:
            break
        yield kind, position + header, position + size
        position += size
        count += 1
        if count > MAX_BOXES:
            raise AudioError("too many MP4 boxes")


def read_moov(handle, file_size: int) -> tuple[bytes, str]:
    """The bytes of the top-level moov box and the major brand (ftyp)."""
    position = 0
    brand = ""
    while position + 8 <= file_size:
        handle.seek(position)
        head = handle.read(16)
        if len(head) < 8:
            break
        size, kind = struct.unpack_from(">I4s", head)
        header = 8
        if size == 1:
            size, header = struct.unpack_from(">Q", head, 8)[0], 16
        elif size == 0:
            size = file_size - position
        if size < header:
            raise AudioError("damaged MP4 box")
        if kind == b"ftyp":
            brand = head[header:header + 4].decode("latin-1", "replace").strip()
        if kind == b"moov":
            if size > MAX_MOOV:
                raise AudioError("MP4 metadata box over the limit")
            handle.seek(position + header)
            return handle.read(size - header), brand
        position += size
    raise AudioError("no moov box: not an MP4 file")


def parse_mp4(handle, file_size: int) -> Mp4Info:
    moov, brand = read_moov(handle, file_size)
    info = Mp4Info("", 0, 0, None, brand=brand)
    _walk(moov, 0, len(moov), info, in_audio=False)
    if not info.codec:
        raise AudioError("no audio track in the MP4 file")
    return info


def movie_seconds(handle, file_size: int) -> float | None:
    """
    The length of any MP4 / MOV (video too) from its movie header; None for a fragmented file, whose length is in its
    fragments. AudioError when there is no moov box (a file cut while it was written does not play).
    """
    moov, brand = read_moov(handle, file_size)
    info = Mp4Info("", 0, 0, None, brand=brand)
    _walk(moov, 0, len(moov), info, in_audio=False)
    return None if not info.duration_s and b"mvex" in moov else info.duration_s


def _walk(data: bytes, start: int, end: int, info: Mp4Info, in_audio: bool) -> None:
    for kind, body, box_end in _boxes(data, start, end):
        if kind == b"mvhd" and info.duration_s is None and body + 4 <= box_end:
            version = data[body]
            if version == 1:
                timescale, duration = struct.unpack_from(">IQ", data, body + 20)
            else:
                timescale, duration = struct.unpack_from(">II", data, body + 12)
            info.duration_s = duration / timescale if timescale else None
        elif kind == b"trak":
            _walk(data, body, box_end, info, in_audio=_is_audio_track(data, body, box_end))
        elif kind == b"stsd" and in_audio and not info.codec:
            entries = body + 8
            if entries + 36 <= box_end:
                info.codec = data[entries + 4:entries + 8].decode("latin-1", "replace")
                info.channels, = struct.unpack_from(">H", data, entries + 24)
                info.sample_rate = struct.unpack_from(">I", data, entries + 32)[0] >> 16
        elif kind == b"meta":
            _walk(data, body + 4, box_end, info, in_audio)            # a full box: version + flags first
        elif kind == b"ilst":
            _ilst(data, body, box_end, info)
        elif kind in CONTAINERS:
            _walk(data, body, box_end, info, in_audio)


def _is_audio_track(data: bytes, start: int, end: int) -> bool:
    index = data.find(b"hdlr", start, end)
    return index >= 0 and data[index + 12:index + 16] == b"soun"


def _ilst(data: bytes, start: int, end: int, info: Mp4Info) -> None:
    for kind, body, box_end in _boxes(data, start, end):
        name = ""
        for inner, inner_body, inner_end in _boxes(data, body, box_end):
            if inner == b"name":
                name = data[inner_body + 4:inner_end].decode("utf-8", "replace")
            if inner != b"data" or inner_body + 8 > inner_end:
                continue
            value_type = struct.unpack_from(">I", data, inner_body)[0] & 0xFFFFFF
            payload = data[inner_body + 8:inner_end]
            if kind == b"covr":
                mime = "image/png" if value_type == 14 or payload[:4] == b"\x89PNG" else "image/jpeg"
                info.pictures.append(Picture(mime, 3, "", payload))
            elif kind in (b"trkn", b"disk") and len(payload) >= 6:
                number, total = struct.unpack_from(">HH", payload, 2)
                text = f"{number}/{total}" if total else str(number)
                info.tags.setdefault("tracknumber" if kind == b"trkn" else "discnumber", []).append(text)
            elif kind == b"gnre" and len(payload) >= 2:
                number = struct.unpack_from(">H", payload)[0] - 1
                if 0 <= number < len(GENRES):
                    info.tags.setdefault("genre", []).append(GENRES[number])
            elif value_type == 1:
                text = payload.decode("utf-8", "replace")
                key = ILST_KEYS.get(kind) or (f"----:{name}" if kind == b"----" and name else
                                              kind.decode("latin-1", "replace"))
                if text:
                    info.tags.setdefault(key, []).append(text)
