"""
L5.3c - CarlEgid's own MP4 / M4A reader (engine/formats/audio/mp4.py), on files built box by box in memory:

  - mvhd duration (version 0 and 1), the first audio track's codec / channels / sample rate (a video track skipped);
  - iTunes ilst tags: text atoms, freeform '----' names, trkn / disk numbers, gnre genres, covr pictures (PNG / JPEG);
  - ftyp brand, 64-bit and to-end box sizes, damaged / missing / oversized moov and no audio track raise AudioError.
"""

from __future__ import annotations

import io
import struct

import pytest

from engine.formats.audio import AudioError
from engine.formats.audio import mp4
from engine.formats.audio.id3 import GENRES


def box(kind: bytes, body: bytes = b"") -> bytes:
    return struct.pack(">I4s", 8 + len(body), kind) + body


def full(kind: bytes, body: bytes) -> bytes:
    return box(kind, b"\x00\x00\x00\x00" + body)


def mvhd(timescale: int, duration: int, version: int = 0) -> bytes:
    if version == 1:
        return box(b"mvhd", bytes([1]) + b"\x00" * 19 + struct.pack(">IQ", timescale, duration))
    return box(b"mvhd", bytes([0]) + b"\x00" * 11 + struct.pack(">II", timescale, duration))


def hdlr(handler: bytes) -> bytes:
    return full(b"hdlr", b"\x00" * 4 + handler + b"\x00" * 12)


def stsd(codec: bytes, channels: int, rate: int) -> bytes:
    entry = b"\x00" * 4 + codec + b"\x00" * 16 + struct.pack(">H", channels) + b"\x00" * 6 + struct.pack(">I", rate << 16)
    return full(b"stsd", b"\x00\x00\x00\x01" + entry)


def trak(handler: bytes, codec: bytes, channels: int = 2, rate: int = 44100) -> bytes:
    stbl = box(b"stbl", stsd(codec, channels, rate))
    return box(b"trak", box(b"mdia", hdlr(handler) + box(b"minf", stbl)))


def data_atom(value_type: int, payload: bytes) -> bytes:
    return box(b"data", struct.pack(">I", value_type) + b"\x00" * 4 + payload)


def ilst(*items: bytes) -> bytes:
    return box(b"udta", full(b"meta", hdlr(b"mdir") + box(b"ilst", b"".join(items))))


def mp4_file(moov_body: bytes, brand: bytes = b"M4A ", mdat: bytes = b"\x00" * 32) -> bytes:
    return box(b"ftyp", brand + b"\x00\x00\x00\x00") + box(b"mdat", mdat) + box(b"moov", moov_body)


def parse(data: bytes) -> mp4.Mp4Info:
    return mp4.parse_mp4(io.BytesIO(data), len(data))


def test_stream_properties_and_brand():
    info = parse(mp4_file(mvhd(1000, 12500) + trak(b"vide", b"avc1", 0, 0) + trak(b"soun", b"mp4a", 2, 48000)))
    assert info.brand == "M4A"
    assert info.codec == "mp4a" and info.channels == 2 and info.sample_rate == 48000
    assert info.duration_s == pytest.approx(12.5)


def test_mvhd_version_1_and_zero_timescale():
    assert parse(mp4_file(mvhd(48000, 96000, version=1) + trak(b"soun", b"alac"))).duration_s == pytest.approx(2.0)
    assert parse(mp4_file(mvhd(0, 5) + trak(b"soun", b"alac"))).duration_s is None


def test_ilst_tags_numbers_genre_and_pictures():
    png = b"\x89PNG\r\n\x1a\n" + b"x" * 8
    jpeg = b"\xff\xd8\xff" + b"y" * 8
    freeform = box(b"----", box(b"mean", b"\x00" * 4 + b"com.apple.iTunes")
                   + box(b"name", b"\x00" * 4 + b"MOOD") + data_atom(1, b"calm"))
    tags = ilst(
        box(b"\xa9nam", data_atom(1, "Canzone è".encode())),
        box(b"\xa9ART", data_atom(1, b"Artist")),
        box(b"\xa9cmt", data_atom(1, b"")),                                   # empty text is dropped
        box(b"tmpo", data_atom(1, b"120")),                                   # unknown key keeps its atom name
        box(b"trkn", data_atom(0, struct.pack(">HHHH", 0, 3, 12, 0))),
        box(b"disk", data_atom(0, struct.pack(">HHH", 0, 1, 0))),
        box(b"gnre", data_atom(0, struct.pack(">H", 1))),
        box(b"gnre", data_atom(0, struct.pack(">H", 0))),                     # genre 0 is out of range
        box(b"covr", data_atom(14, b"not-really") + data_atom(13, jpeg)),
        box(b"covr", data_atom(13, png)),
        freeform,
    )
    info = parse(mp4_file(mvhd(10, 10) + trak(b"soun", b"mp4a") + tags))
    assert info.tags["title"] == ["Canzone è"]
    assert info.tags["artist"] == ["Artist"]
    assert "comment" not in info.tags
    assert info.tags["tmpo"] == ["120"]
    assert info.tags["tracknumber"] == ["3/12"]
    assert info.tags["discnumber"] == ["1"]
    assert info.tags["genre"] == [GENRES[0]]
    assert info.tags["----:MOOD"] == ["calm"]
    assert [p.mime for p in info.pictures] == ["image/png", "image/jpeg", "image/png"]
    assert info.pictures[1].data == jpeg and info.pictures[1].type == 3


def test_large_size_and_to_end_boxes():
    moov_body = mvhd(1, 4) + trak(b"soun", b"mp4a", 1, 22050)
    large = struct.pack(">I4sQ", 1, b"moov", 16 + len(moov_body)) + moov_body
    data = box(b"ftyp", b"isom") + struct.pack(">I4sQ", 1, b"free", 16) + large
    info = parse(data)
    assert info.brand == "isom" and info.channels == 1 and info.sample_rate == 22050
    to_end = box(b"ftyp", b"mp42") + struct.pack(">I4s", 0, b"moov") + moov_body
    assert parse(to_end).duration_s == 4.0


def test_inner_box_with_size_zero_spans_its_parent():
    inner = struct.pack(">I4s", 0, b"trak") + box(b"mdia", hdlr(b"soun") + box(b"minf", box(b"stbl", stsd(b"Opus", 2, 48000))))
    assert parse(mp4_file(mvhd(1, 1) + inner)).codec == "Opus"


def test_damaged_and_missing_moov():
    with pytest.raises(AudioError, match="no moov"):
        parse(box(b"ftyp", b"M4A ") + box(b"mdat", b"abc"))
    with pytest.raises(AudioError, match="damaged"):
        parse(struct.pack(">I4s", 4, b"ftyp") + b"\x00" * 8)
    with pytest.raises(AudioError, match="no moov"):
        parse(b"\x00\x00")


def test_moov_over_the_limit(monkeypatch):
    monkeypatch.setattr(mp4, "MAX_MOOV", 16)
    with pytest.raises(AudioError, match="over the limit"):
        parse(mp4_file(mvhd(1, 1) + trak(b"soun", b"mp4a")))


def test_no_audio_track_and_truncated_children():
    with pytest.raises(AudioError, match="no audio track"):
        parse(mp4_file(mvhd(1, 1) + trak(b"vide", b"avc1")))
    # a child box claiming more bytes than its parent stops the walk instead of reading past the end
    broken = struct.pack(">I4s", 9999, b"trak") + b"\x00" * 8
    with pytest.raises(AudioError, match="no audio track"):
        parse(mp4_file(mvhd(1, 1) + broken))
    truncated_large = struct.pack(">I4s", 1, b"trak")                     # 64-bit size without its 8 bytes
    with pytest.raises(AudioError):
        parse(mp4_file(mvhd(1, 1) + truncated_large))


def test_too_many_boxes(monkeypatch):
    monkeypatch.setattr(mp4, "MAX_BOXES", 3)
    with pytest.raises(AudioError, match="too many"):
        parse(mp4_file(box(b"free") * 6 + trak(b"soun", b"mp4a")))
