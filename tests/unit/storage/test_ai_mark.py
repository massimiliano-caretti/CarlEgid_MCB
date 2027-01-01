"""
The machine-readable "AI-generated" mark (engine/storage/ai_mark.py, ai_mark_formats.py; LC-1, EU AI Act art. 50(2)):
every file type gets it and still opens with the same pixels / audio frames, a second mark changes nothing, metadata
already there is kept, the owner's switch leaves only his own files unmarked, and a mark that fails never fails the
generation.
"""

from __future__ import annotations

import io
import shutil
import subprocess
import wave
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.storage import ai_mark, ai_mark_formats
from engine.storage.ai_mark_formats import DIGITAL_SOURCE_TYPE, TEXT

Image = pytest.importorskip("PIL.Image")
ImageSequence = pytest.importorskip("PIL.ImageSequence")
FFMPEG = shutil.which("ffmpeg")


def _noise(width: int = 50, height: int = 40, mode: str = "RGB", seed: int = 0):
    import random

    generator = random.Random(seed)
    size = width * height * len(mode)
    return Image.frombytes(mode, (width, height), bytes(generator.randrange(256) for _ in range(size)))


def _pixels(path: Path) -> list[bytes]:
    with Image.open(path) as image:
        return [frame.convert("RGBA").tobytes() for frame in ImageSequence.Iterator(image)]


def _xmp(path: Path) -> str:
    with Image.open(path) as image:
        value = image.info.get("xmp") or image.info.get("XML:com.adobe.xmp") or b""
    return value.decode("utf-8") if isinstance(value, bytes) else str(value)


def _pictures(folder: Path) -> list[Path]:
    made = []
    for name, save in (("a.png", {}), ("a.jpg", {"quality": 90}), ("lossy.webp", {"quality": 80}),
                       ("lossless.webp", {"lossless": True})):
        _noise().save(folder / name, **save)
        made.append(folder / name)
    _noise(mode="RGBA").save(folder / "alpha.webp", lossless=True)
    frames = [_noise(seed=seed) for seed in range(3)]
    frames[0].save(folder / "video.webp", save_all=True, append_images=frames[1:], duration=40, loop=0, quality=90)
    return made + [folder / "alpha.webp", folder / "video.webp"]


def test_every_picture_is_marked_and_keeps_its_pixels(tmp_path):
    for path in _pictures(tmp_path):
        before = _pixels(path)
        assert ai_mark.mark(path) is True, path.name
        assert _pixels(path) == before, path.name                 # the same pixels, every frame of the video too
        assert "trainedAlgorithmicMedia" in _xmp(path), path.name
        once = path.read_bytes()
        assert ai_mark.mark(path) is True and path.read_bytes() == once, path.name     # idempotent
    with Image.open(tmp_path / "a.png") as image:
        assert image.info["Comment"] == TEXT
    assert not list(tmp_path.glob(".*.mark"))                     # no temporary file left


def test_a_picture_keeps_the_metadata_it_had(tmp_path):
    from PIL import PngImagePlugin

    theirs = ('<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
              '<rdf:Description rdf:about="" xmlns:dc="http://purl.org/dc/elements/1.1/" dc:format="theirs"/>'
              '</rdf:RDF></x:xmpmeta>')
    info = PngImagePlugin.PngInfo()
    info.add_itxt("XML:com.adobe.xmp", theirs)
    info.add_text("prompt", '{"1": "the workflow"}')
    _noise().save(tmp_path / "a.png", pnginfo=info)
    _noise().save(tmp_path / "a.jpg", xmp=theirs.encode(), exif=b"Exif\0\0MM\0*\0\0\0\x08\0\0\0\0\0\0")
    for path in (tmp_path / "a.png", tmp_path / "a.jpg"):
        assert ai_mark.mark(path)
        xmp = _xmp(path)
        assert 'dc:format="theirs"' in xmp and DIGITAL_SOURCE_TYPE in xmp and xmp.count("x:xmpmeta") == 2
    with Image.open(tmp_path / "a.png") as image:
        assert image.info["prompt"] == '{"1": "the workflow"}'
    with Image.open(tmp_path / "a.jpg") as image:
        assert image.getexif() is not None and image.info.get("exif", b"").startswith(b"Exif")


def _wav(path: Path, frames: int = 8001) -> None:
    with wave.open(str(path), "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(16000)
        out.writeframes(bytes(range(256)) * (frames * 2 // 256) + b"\x01" * (frames * 2 % 256))


def _frames(path: Path):
    with wave.open(str(path)) as source:
        return source.getparams(), source.readframes(source.getnframes())


def test_a_wav_is_marked_without_any_package_and_keeps_its_frames(tmp_path, monkeypatch):
    monkeypatch.setitem(__import__("sys").modules, "mutagen", None)      # the byte writer alone
    path = tmp_path / "speech.wav"
    _wav(path)
    before = _frames(path)
    assert ai_mark.mark(path) is True
    assert _frames(path) == before
    data = path.read_bytes()
    assert b"id3 " in data and DIGITAL_SOURCE_TYPE.encode() in data and TEXT.encode() in data
    assert ai_mark.mark(path) and path.read_bytes() == data
    assert ai_mark.mark_bytes(data, "wav") == data                    # the same on bytes: already marked


def test_an_mp3_tag_is_written_or_extended_without_any_package(monkeypatch):
    monkeypatch.setitem(__import__("sys").modules, "mutagen", None)
    audio = b"\xff\xfb\x90\x64" + b"\x00" * 400                         # one MPEG frame header and its bytes
    fresh = ai_mark.mark_bytes(audio, ".mp3")
    assert fresh.endswith(audio) and fresh.startswith(b"ID3\x04") and b"DigitalSourceType" in fresh
    theirs = b"TIT2" + (6).to_bytes(4, "big") + b"\0\0" + b"\x00Title"
    tagged = b"ID3\x03\x00\x00" + ai_mark_formats._syncsafe(len(theirs) + 20) + theirs + b"\0" * 20 + audio
    marked = ai_mark.mark_bytes(tagged, "mp3")
    assert marked.startswith(b"ID3\x03") and b"TIT2" in marked and b"TXXX" in marked and marked.endswith(audio)
    assert ai_mark.mark_bytes(marked, "mp3") == marked


def _md5_of_streams(path: Path) -> str:
    """The streams' packets (no decoding): unchanged audio / video bytes give the same digest."""
    return subprocess.run([FFMPEG, "-loglevel", "error", "-i", str(path), "-map", "0", "-c", "copy", "-f", "md5", "-"],
                          capture_output=True, text=True, timeout=60, check=True).stdout


@pytest.mark.skipif(FFMPEG is None, reason="ffmpeg makes the test files")
@pytest.mark.parametrize("name, codec", [("a.mp3", []), ("tagged.mp3", ["-metadata", "comment=theirs"]),
                                         ("a.flac", []), ("a.ogg", ["-c:a", "libvorbis"]),
                                         ("a.opus", ["-c:a", "libopus"]), ("a.m4a", ["-c:a", "aac"]),
                                         ("a.mp4", ["-c:v", "libx264", "-pix_fmt", "yuv420p"])])
def test_audio_and_video_keep_their_frames(tmp_path, name, codec):
    mutagen = pytest.importorskip("mutagen")
    path = tmp_path / name
    source = ["-f", "lavfi", "-i", "testsrc=size=64x48:rate=10"] if name.endswith(".mp4") else \
        ["-f", "lavfi", "-i", "sine=d=1"]
    made = subprocess.run([FFMPEG, "-loglevel", "error", "-y", *source, "-t", "1", *codec, str(path)],
                          capture_output=True, timeout=60)
    if made.returncode != 0:
        pytest.skip(f"this ffmpeg cannot write {name}")
    before = _md5_of_streams(path)
    assert ai_mark.mark(path) is True
    assert _md5_of_streams(path) == before
    once = path.read_bytes()
    assert ai_mark.mark(path) is True and path.read_bytes() == once
    tags = mutagen.File(path).tags
    text = tags.pprint() if hasattr(tags, "pprint") else str(tags)
    assert DIGITAL_SOURCE_TYPE in text and TEXT in text
    if name == "tagged.mp3":
        assert "theirs" in text


@pytest.mark.skipif(FFMPEG is None, reason="ffmpeg makes the test files")
def test_opus_and_flac_answers_are_marked_in_memory(tmp_path):
    pytest.importorskip("mutagen")
    for name in ("a.flac", "a.ogg"):
        path = tmp_path / name
        subprocess.run([FFMPEG, "-loglevel", "error", "-y", "-f", "lavfi", "-i", "sine=d=1",
                        *(["-c:a", "libopus"] if name.endswith(".ogg") else []), str(path)], timeout=60, check=True)
        marked = ai_mark.mark_bytes(path.read_bytes(), name.rsplit(".", 1)[1])
        assert DIGITAL_SOURCE_TYPE.encode() in marked
        (tmp_path / f"marked_{name}").write_bytes(marked)
        assert _md5_of_streams(tmp_path / f"marked_{name}") == _md5_of_streams(path)


def test_without_mutagen_the_other_formats_stay_as_they_were(tmp_path, monkeypatch, caplog):
    monkeypatch.setitem(__import__("sys").modules, "mutagen", None)
    path = tmp_path / "a.flac"
    path.write_bytes(b"fLaC not really")
    assert ai_mark.mark(path) is False and path.read_bytes() == b"fLaC not really"
    assert "mutagen is not installed" in caplog.text
    assert ai_mark.mark_bytes(b"\x00" * 8, "opus") == b"\x00" * 8       # never raises either


def test_a_failing_mark_never_fails_and_leaves_the_file(tmp_path, monkeypatch, caplog):
    broken = tmp_path / "broken.png"
    broken.write_bytes(b"\x89PNG\r\n\x1a\nnot a chunk")
    assert ai_mark.mark(broken) is False and broken.read_bytes() == b"\x89PNG\r\n\x1a\nnot a chunk"

    def explode(data):
        raise RuntimeError("disk on fire")
    monkeypatch.setitem(ai_mark_formats.BY_SUFFIX, ".png", explode)
    _noise().save(tmp_path / "a.png")
    before = (tmp_path / "a.png").read_bytes()
    assert ai_mark.mark(tmp_path / "a.png") is False and (tmp_path / "a.png").read_bytes() == before
    assert ai_mark.mark_bytes(before, "png") == before
    assert ai_mark.mark(tmp_path / "missing.png") is False
    assert "disk on fire" in caplog.text
    notes = tmp_path / "notes.txt"
    notes.write_text("x")
    assert ai_mark.mark(notes) is False and notes.read_text() == "x"      # not a media type: never touched


# ----- who is marked -------------------------------------------------------------------------------------------------

class Users:
    def __init__(self, **roles):
        self.roles = roles

    def get(self, user_id):
        return {"id": user_id, "role": self.roles[user_id]} if user_id in self.roles else None


def _context(ai_mark_on: bool, restricted: bool = False, user_id: str | None = None):
    settings = SimpleNamespace(media=SimpleNamespace(ai_mark=ai_mark_on))
    return SimpleNamespace(services=SimpleNamespace(settings=settings, users=Users(boss="admin", guest="user")),
                           restricted=restricted, user_id=user_id)


def test_the_switch_leaves_only_the_owners_own_files_unmarked(tmp_path):
    import asyncio

    cases = [  # (switch on, restricted, user, marked)
        (True, False, None, True), (False, False, None, False), (False, False, "boss", False),
        (False, True, None, True), (False, False, "guest", True), (False, False, "unknown", True),
    ]
    for index, (on, restricted, user, expected) in enumerate(cases):
        path = tmp_path / f"{index}.png"
        _noise().save(path)
        asyncio.run(ai_mark.mark_for(_context(on, restricted, user), [path]))
        assert ("trainedAlgorithmicMedia" in _xmp(path)) is expected, (on, restricted, user)
    assert ai_mark.wanted(SimpleNamespace(), owner=True) is True          # no media section: the legal default
    assert ai_mark.wanted(SimpleNamespace(media=SimpleNamespace(ai_mark=False)), owner=False) is True
    assert ai_mark.owner_of(None) is False
    from engine.security.auth.access_policy import ROLE_ADMIN
    assert ai_mark.ADMIN == ROLE_ADMIN
    no_store = SimpleNamespace(services=SimpleNamespace(), restricted=False, user_id="someone")
    assert ai_mark.owner_of(no_store) is False                            # unknown: marked


def test_bytes_follow_the_same_rule():
    picture = io.BytesIO()
    _noise().save(picture, format="JPEG")
    data = picture.getvalue()
    off = SimpleNamespace(media=SimpleNamespace(ai_mark=False))
    assert ai_mark.marked(data, "jpeg", off, owner=True) == data
    assert DIGITAL_SOURCE_TYPE.encode() in ai_mark.marked(data, "jpeg", off, owner=False)
