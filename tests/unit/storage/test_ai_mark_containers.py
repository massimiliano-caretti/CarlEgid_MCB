"""
The "AI-generated" mark in FLAC and MP4 / M4A / MOV files, written without any package (engine/storage/
ai_mark_containers.py, the owner's choice of 2026-12-11): the frames stay the same bytes and decode the same, the
chunk offsets of a "faststart" file follow the media data, the tags already there are kept, and a second pass changes
nothing.
"""

from __future__ import annotations

import shutil
import struct
import subprocess
import sys
from pathlib import Path

import pytest

from engine.storage import ai_mark, ai_mark_containers
from engine.storage.ai_mark_containers import XMP_UUID
from engine.storage.ai_mark_formats import DIGITAL_SOURCE_TYPE, TEXT, NotSupported

FFMPEG = shutil.which("ffmpeg")
FFPROBE = shutil.which("ffprobe")


@pytest.fixture
def no_mutagen(monkeypatch):
    monkeypatch.setitem(sys.modules, "mutagen", None)


def _run(*args: str) -> str:
    return subprocess.run(list(args), capture_output=True, text=True, timeout=60, check=True).stdout


def _digests(path: Path) -> tuple[str, str]:
    """The streams' packets copied and the frames decoded: both the same when nothing but metadata changed."""
    copied = _run(FFMPEG, "-loglevel", "error", "-i", str(path), "-map", "0", "-c", "copy", "-f", "md5", "-")
    decoded = _run(FFMPEG, "-loglevel", "error", "-i", str(path), "-map", "0", "-f", "md5", "-")
    return copied, decoded


def _tags(path: Path) -> str:
    return _run(FFPROBE, "-loglevel", "error", "-show_entries", "format_tags:stream_tags", "-of", "compact", str(path))


VIDEO = ["-f", "lavfi", "-i", "testsrc=size=64x48:rate=10", "-f", "lavfi", "-i", "sine=d=1", "-t", "1",
         "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest"]
SOUND = ["-f", "lavfi", "-i", "sine=d=1"]
FILES = [("a.flac", SOUND, None), ("tagged.flac", SOUND + ["-metadata", "comment=theirs"], "theirs"),
         ("a.m4a", SOUND + ["-c:a", "aac"], None), ("a.mp4", VIDEO, None),
         ("fast.mp4", VIDEO + ["-movflags", "+faststart"], None),
         ("tagged.mov", VIDEO + ["-metadata", "comment=theirs"], "theirs")]


@pytest.mark.skipif(FFMPEG is None or FFPROBE is None, reason="ffmpeg makes and reads the test files")
@pytest.mark.parametrize("name, arguments, theirs", FILES)
def test_flac_and_mp4_are_marked_without_any_package(tmp_path, no_mutagen, name, arguments, theirs):
    path = tmp_path / name
    made = subprocess.run([FFMPEG, "-loglevel", "error", "-y", *arguments, str(path)], capture_output=True, timeout=60)
    if made.returncode != 0:
        pytest.skip(f"this ffmpeg cannot write {name}")
    before = _digests(path)
    assert ai_mark.mark(path) is True
    assert _digests(path) == before
    once = path.read_bytes()
    assert ai_mark.mark(path) is True and path.read_bytes() == once            # idempotent
    tags = _tags(path)
    assert DIGITAL_SOURCE_TYPE in tags
    if theirs:
        assert f"comment={theirs}" in tags.lower() and TEXT not in tags        # never over somebody's comment
    else:
        assert TEXT in tags
    if name.endswith((".mp4", ".m4a", ".mov")):
        assert XMP_UUID in once and b"trainedAlgorithmicMedia" in once.split(XMP_UUID, 1)[1]


@pytest.mark.skipif(FFMPEG is None, reason="ffmpeg makes the test files")
def test_mutagen_reads_the_byte_written_tags(tmp_path, monkeypatch):
    mutagen = pytest.importorskip("mutagen")
    for name, arguments, _ in FILES[:4]:
        path = tmp_path / name
        if subprocess.run([FFMPEG, "-loglevel", "error", "-y", *arguments, str(path)], timeout=60).returncode:
            pytest.skip(f"this ffmpeg cannot write {name}")
        monkeypatch.setitem(sys.modules, "mutagen", None)
        assert ai_mark.mark(path) is True
        monkeypatch.setitem(sys.modules, "mutagen", mutagen)
        text = mutagen.File(path).tags.pprint()
        assert DIGITAL_SOURCE_TYPE in text


# ----- synthetic files: the layouts ffmpeg does not make ------------------------------------------------------------

def _box(kind: bytes, payload: bytes) -> bytes:
    return struct.pack(">I4s", len(payload) + 8, kind) + payload


def _movie(offsets: list[int], *, faststart: bool, wide: str = "stco") -> tuple[bytes, bytes]:
    """ftyp, moov (one track, chunk offsets into mdat) and mdat, moov first when `faststart`; and mdat's media."""
    media = bytes(range(64))
    fmt = ">I" if wide == "stco" else ">Q"

    def moov(base: int) -> bytes:
        table = struct.pack(">II", 0, len(offsets)) + b"".join(struct.pack(fmt, base + item) for item in offsets)
        stbl = _box(b"stbl", _box(wide.encode(), table))
        return _box(b"moov", _box(b"mvhd", b"\0" * 100) + _box(b"trak", _box(b"mdia", _box(b"minf", stbl))))

    ftyp = _box(b"ftyp", b"isom\0\0\x02\0isom")
    mdat = _box(b"mdat", media)
    if faststart:
        size = len(moov(0))
        return ftyp + moov(len(ftyp) + size + 8) + mdat, media
    return ftyp + mdat + moov(len(ftyp) + 8), media


def _chunks(data: bytes) -> list[bytes]:
    """The bytes every chunk offset of the file points at (4 bytes each)."""
    moov_start = next(start for kind, start, _, _ in ai_mark_containers._boxes(data) if kind == b"moov")
    moov_end = next(end for kind, _, _, end in ai_mark_containers._boxes(data) if kind == b"moov")
    moov = data[moov_start:moov_end]
    found = []
    for kind, entries, count in ai_mark_containers._chunk_tables(moov):
        fmt, width = (">I", 4) if kind == b"stco" else (">Q", 8)
        for entry in range(count):
            (offset,) = struct.unpack_from(fmt, moov, entries + entry * width)
            found.append(data[offset:offset + 4])
    return found


@pytest.mark.parametrize("faststart", [True, False])
@pytest.mark.parametrize("wide", ["stco", "co64"])
def test_chunk_offsets_follow_the_media_data(faststart, wide):
    data, media = _movie([0, 16, 40], faststart=faststart, wide=wide)
    assert _chunks(data) == [media[0:4], media[16:20], media[40:44]]
    marked = ai_mark_containers.mp4(data)
    assert _chunks(marked) == _chunks(data)
    assert media in marked and DIGITAL_SOURCE_TYPE.encode() in marked
    assert ai_mark_containers.mp4(marked) == marked


def test_a_size_zero_media_box_gets_its_real_size():
    data, media = _movie([8], faststart=True)
    data = data[:-len(media) - 8] + struct.pack(">I4s", 0, b"mdat") + media      # "to the end of the file"
    marked = ai_mark_containers.mp4(data)
    assert _chunks(marked) == [media[8:12]]
    assert marked.endswith(merged := marked[marked.index(XMP_UUID) - 8:]) and merged[4:8] == b"uuid"


def test_layouts_it_does_not_handle_stay_as_they_were(tmp_path, no_mutagen, caplog):
    data, _ = _movie([0], faststart=False)
    with pytest.raises(NotSupported):
        ai_mark_containers.mp4(data + _box(b"moof", b"\0" * 8))                 # fragmented
    with pytest.raises(NotSupported):
        ai_mark_containers.mp4(_movie([500], faststart=False)[0])               # an offset outside the file
    with pytest.raises(NotSupported):
        ai_mark_containers.flac(b"fLaC\x80\x00\x00")                            # a block cut short
    path = tmp_path / "fragmented.mp4"
    path.write_bytes(data + _box(b"moof", b"\0" * 8))
    assert ai_mark.mark(path) is False and path.read_bytes() == data + _box(b"moof", b"\0" * 8)
    assert "mutagen is not installed" in caplog.text


def test_a_flac_without_comments_gets_its_block_after_streaminfo():
    streaminfo = bytes([0]) + (34).to_bytes(3, "big") + b"\1" * 34
    padding = bytes([0x80 | 1]) + (10).to_bytes(3, "big") + b"\0" * 10
    frames = b"\xff\xf8audio frames"
    marked = ai_mark_containers.flac(b"fLaC" + streaminfo + padding + frames)
    assert marked.startswith(b"fLaC" + streaminfo[:1]) and marked.endswith(padding[4:] + frames)
    comment = marked[4 + len(streaminfo):]
    assert comment[0] == 4 and b"CarlEgid" in comment and DIGITAL_SOURCE_TYPE.encode() in comment
    assert padding[0] == marked[marked.index(padding[1:4]) - 1]                # padding still the last block
    assert ai_mark_containers.flac(marked) == marked
    id3 = b"ID3\x04\x00\x00\x00\x00\x00\x02ab"
    assert ai_mark_containers.flac(id3 + b"fLaC" + streaminfo + padding + frames).startswith(id3 + b"fLaC")


# ----- Ogg Vorbis / Opus: the formats layer's writer, registered by the application ----------------------------------

@pytest.fixture
def ogg_writer(monkeypatch):
    from engine.formats.audio.ogg import edit_comment_fields

    monkeypatch.setattr(ai_mark, "_REGISTERED", {})
    ai_mark.add_ogg_writer(edit_comment_fields)


@pytest.mark.skipif(FFMPEG is None or FFPROBE is None, reason="ffmpeg makes and reads the test files")
@pytest.mark.parametrize("name, arguments, theirs", [
    ("a.ogg", SOUND + ["-c:a", "libvorbis"], None), ("a.opus", SOUND + ["-c:a", "libopus"], None),
    ("tagged.opus", SOUND + ["-c:a", "libopus", "-metadata", "comment=theirs"], "theirs")])
def test_ogg_is_marked_without_mutagen(tmp_path, no_mutagen, ogg_writer, name, arguments, theirs):
    path = tmp_path / name
    if subprocess.run([FFMPEG, "-loglevel", "error", "-y", *arguments, str(path)], timeout=60).returncode:
        pytest.skip(f"this ffmpeg cannot write {name}")
    before = _digests(path)
    assert ai_mark.mark(path) is True
    assert _digests(path) == before
    once = path.read_bytes()
    assert ai_mark.mark(path) is True and path.read_bytes() == once
    assert ai_mark.mark_bytes(once, "ogg") == once
    tags = _tags(path)
    assert DIGITAL_SOURCE_TYPE in tags and (TEXT not in tags if theirs else TEXT in tags)
    if theirs:
        assert "theirs" in tags


def test_without_the_registered_writer_ogg_needs_mutagen(tmp_path, no_mutagen, monkeypatch, caplog):
    monkeypatch.setattr(ai_mark, "_REGISTERED", {})
    path = tmp_path / "a.opus"
    path.write_bytes(b"OggS not really")
    assert ai_mark.mark(path) is False and path.read_bytes() == b"OggS not really"
    assert "mutagen is not installed" in caplog.text


def test_the_application_registers_the_ogg_writer():
    source = (Path(__file__).resolve().parents[3] / "engine" / "app" / "main.py").read_text(encoding="utf-8")
    assert "add_ogg_writer(edit_comment_fields)" in source.split("def create_app", 1)[1].split("\ndef ", 1)[0]
