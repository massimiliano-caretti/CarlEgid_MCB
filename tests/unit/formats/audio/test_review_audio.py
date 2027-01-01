"""Review r10b (engine/formats/audio): tag writers never lose or corrupt data; hostile SoundFont tables are refused fast."""

from __future__ import annotations

import os
import struct
from pathlib import Path

import pytest

from engine.formats.audio import AudioError, id3
from engine.formats.audio.ogg import _paginate, header_packets, parse_page, pages
from engine.formats.audio.riff import MAX_CHUNKS, parse_riff, rebuild
from engine.formats.audio.soundfont import read_soundfont
from engine.formats.audio.tags import read_audio_info, write_tags
from tests.support.samples import audio_samples as samples


def test_a_packet_starting_a_new_page_is_not_marked_as_continued():
    # The first packet fills exactly 254 lacing values (253 x 255 + 1 byte): the 255th entry ends it, so the second
    # packet starts a fresh page that must NOT carry the "continued" flag (a decoder would glue the two together)
    first, second = b"a" * (253 * 255 + 1), b"b" * 10
    built = _paginate([first + b"x" * 254, second], serial=7, first_sequence=1)
    data = b"".join(built)
    found = list(pages(data))
    assert len(found) == 2 and found[1].flags & 1 == 0
    assert header_packets(data, 2)[0] == [first + b"x" * 254, second]
    # A packet that really spans the page boundary keeps the flag
    spanning = b"".join(_paginate([b"c" * (300 * 255)], serial=7, first_sequence=1))
    assert [page.flags & 1 for page in pages(spanning)] == [0, 1]


def test_wav_trailing_id3v1_survives_a_tag_edit(tmp_path):
    path = samples.wav_file(tmp_path / "t.wav")
    trailer = samples.id3v1("Old", "Artist")
    path.write_bytes(path.read_bytes() + trailer)
    data = path.read_bytes()
    info = parse_riff(data, len(data))
    rebuilt = rebuild(data, info, id3.build_tag([id3.text_frame("TIT2", ["New"], 4)], 4), {})
    assert rebuilt.endswith(trailer)                                  # kept as it was, after the RIFF
    size = struct.unpack("<I", rebuilt[4:8])[0]
    assert rebuilt[8 + size:] == trailer                              # outside the RIFF size
    again = parse_riff(rebuilt[:8 + size], 8 + size)
    assert [c.id for c in again.chunks if c.id != b"id3 "] == [c.id for c in info.chunks if c.id[:3] != b"TAG"]


def test_wav_with_too_many_chunks_is_not_rewritten(tmp_path):
    body = b"WAVE" + b"fmt " + struct.pack("<I", 16) + struct.pack("<HHIIHH", 1, 1, 8000, 16000, 2, 16)
    body += (b"junk" + struct.pack("<I", 0)) * MAX_CHUNKS + b"data" + struct.pack("<I", 4) + b"\0" * 4
    data = b"RIFF" + struct.pack("<I", len(body)) + body
    info = parse_riff(data, len(data))
    with pytest.raises(AudioError, match="chunks"):
        rebuild(data, info, b"", {})


def test_encrypted_id3_frames_are_copied_untouched():
    payload = b"\x80" + b"secret-bytes"                               # method byte + encrypted data
    frame = b"TIT3" + struct.pack(">I", len(payload)) + b"\x00\x40" + payload       # v2.3 flag 0x0040: encrypted
    body = frame + b"\0" * 16
    size = len(body)
    tag_bytes = b"ID3\x03\x00\x00" + bytes(((size >> 21) & 0x7F, (size >> 14) & 0x7F, (size >> 7) & 0x7F,
                                             size & 0x7F)) + body
    tag = id3.parse_tag(tag_bytes)
    frames, version, _notes = id3.edit_frames(tag, {"title": ["T"]}, None, False)
    rebuilt = id3.parse_tag(id3.build_tag(frames, version))
    kept = next(f for f in rebuilt.frames if f.id == "TIT3")
    assert kept.encrypted and kept.data == payload and kept.flags == 0x40


def test_mp3_whose_tag_runs_past_the_end_is_not_emptied(tmp_path):
    path = samples.mp3_file(tmp_path / "s.mp3")
    data = bytearray(path.read_bytes())
    data[6:10] = bytes((0x7F, 0x7F, 0x7F, 0x7F))                    # the tag claims 256 MB
    path.write_bytes(bytes(data))
    with pytest.raises(AudioError, match="past the end"):
        write_tags(path, {"title": ["x"]}, backend="pure")
    assert path.read_bytes() == bytes(data)


@pytest.mark.skipif(os.name != "posix", reason="POSIX permissions")
def test_tag_edit_keeps_the_file_permissions(tmp_path):
    path = samples.flac_file(tmp_path / "private.flac")
    path.chmod(0o600)
    write_tags(path, {"title": ["Private"]}, backend="pure")
    assert path.stat().st_mode & 0o777 == 0o600
    assert read_audio_info(path, backend="pure").tags["title"] == ["Private"]


def test_soundfont_with_overlapping_tables_is_refused(tmp_path):
    path = samples.soundfont_file(tmp_path / "ok.sf2")
    assert read_soundfont(path).presets                                # the well-formed one reads
    data = bytearray(path.read_bytes())
    # The second preset's bag index goes back below the first one's: the ranges would overlap
    offset = data.index(b"Kit") + 24
    data[offset:offset + 2] = struct.pack("<H", 0)
    first = data.index(b"Sine Lead") + 24
    data[first:first + 2] = struct.pack("<H", 1)
    bad = tmp_path / "bad.sf2"
    bad.write_bytes(bytes(data))
    with pytest.raises(AudioError, match="ascending"):
        read_soundfont(bad)


def test_ogg_first_page_still_parses_after_a_rewrite(tmp_path):
    path = samples.ogg_file(tmp_path / "v.ogg")
    write_tags(path, {"title": ["A" * 70000]}, backend="pure")      # a comment spanning several pages
    data = path.read_bytes()
    assert parse_page(data, 0).sequence == 0
    assert read_audio_info(Path(path), backend="pure").tags["title"] == ["A" * 70000]
