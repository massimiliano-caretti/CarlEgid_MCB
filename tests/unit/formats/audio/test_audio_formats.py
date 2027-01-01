"""
I47 audio formats (engine/formats/audio), without the tool layer:

  - tags read by mutagen AND by CarlEgid's own parsers agree (MP3 ID3v2.3 + ID3v1, FLAC, Ogg Vorbis, Opus, WAV
    LIST/INFO, AIFF NAME); stream properties (duration, rate, channels);
  - tags written by both backends (title, artist, track, date, comment, lyrics, cover; a key removed), read back by
    both; the audio bytes after the tags are unchanged; an MP4 without mutagen gives a clear message;
  - the Ogg writer re-paginates the headers with valid CRCs and renumbered pages;
  - tracker modules MOD / XM / S3M / IT: title, channels, orders, samples / instruments, message, the estimated length
    (speed / tempo / breaks followed) and a looping song; go.mod and text files are not modules;
  - playlists .m3u8 / .pls / .cue read and written (round trip), cue lengths, missing entries;
  - samples decoded from WAV / AIFF without ffmpeg, waveform + spectrogram PNG (the dominant frequency);
  - ffmpeg conversions (skipped when ffmpeg is missing); damaged files give AudioError.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from engine.formats.audio import AudioError, audio_family, is_tracker_file
from engine.formats.audio.tags import load_cover, normal_changes, read_audio_info, write_tags
from tests.support.samples import audio_samples as samples

needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")


def build(tmp_path: Path) -> dict[str, Path]:
    return {
        "mp3": samples.mp3_file(tmp_path / "song.mp3"),
        "flac": samples.flac_file(tmp_path / "song.flac"),
        "ogg": samples.ogg_file(tmp_path / "song.ogg", "vorbis"),
        "opus": samples.ogg_file(tmp_path / "song.opus", "opus"),
        "wav": samples.wav_file(tmp_path / "song.wav"),
        "aiff": samples.aiff_file(tmp_path / "song.aiff"),
    }


EXPECTED = {"mp3": ("MP3", "Sine", "Tester", 1.05), "flac": ("FLAC", "Flac Song", "Flacker", 2.0),
            "ogg": ("Ogg Vorbis", "Ogg Song", "Ogger", 2.0), "opus": ("Opus", "Ogg Song", "Ogger", 2.0),
            "wav": ("WAV", "Wave Title", "Waver", 1.0), "aiff": ("AIFF", "Aiff Name", None, 1.0)}


@pytest.mark.parametrize("backend", ["auto", "pure"])
def test_tags_and_stream_read_by_both_backends(tmp_path, backend):
    for kind, path in build(tmp_path).items():
        info = read_audio_info(path, backend)
        fmt, title, artist, seconds = EXPECTED[kind]
        assert info.format == fmt, (kind, backend)
        assert info.tags.get("title") == [title], (kind, backend, info.tags)
        if artist:
            assert info.tags.get("artist") == [artist]
        assert info.duration_s == pytest.approx(seconds, rel=0.1), (kind, backend)
    mp3 = read_audio_info(tmp_path / "song.mp3", backend)
    assert mp3.tags["genre"] == ["Rock"] and mp3.tags["tracknumber"] == ["2/9"] and mp3.tags["date"] == ["2001"]
    assert "ID3v1" in mp3.tag_formats and mp3.sample_rate == 44100 and mp3.channels == 2
    assert read_audio_info(tmp_path / "song.opus", backend).sample_rate == 48000


def test_pure_backend_is_used_without_mutagen(tmp_path, monkeypatch):
    from engine.formats.audio import tags

    monkeypatch.setattr(tags, "mutagen_available", lambda: False)
    info = read_audio_info(samples.mp3_file(tmp_path / "a.mp3"))
    assert info.backend == "CarlEgid" and info.tags["title"] == ["Sine"]


@pytest.mark.parametrize("backend", ["auto", "pure"])
def test_tags_written_and_read_back(tmp_path, backend):
    cover_path = tmp_path / "cover.png"
    cover_path.write_bytes(samples.png_bytes())
    changes = normal_changes({"title": "Nuovo ✓", "artist": "Someone", "track": "4/10", "year": "1999",
                              "comment": "hello", "lyrics": "line one\nline two"})
    for kind, path in build(tmp_path).items():
        target = tmp_path / f"out_{backend}.{path.suffix[1:]}"
        shutil.copyfile(path, target)
        write_tags(target, changes, cover=load_cover(cover_path), backend=backend)
        for reader in ("auto", "pure"):
            info = read_audio_info(target, reader)
            assert info.tags["title"] == ["Nuovo ✓"], (kind, backend, reader, info.tags)
            assert info.tags["artist"] == ["Someone"] and info.tags["tracknumber"] == ["4/10"]
            assert info.tags["date"] == ["1999"] and info.tags["comment"] == ["hello"]
            assert info.tags["lyrics"] == ["line one\nline two"], (kind, backend, reader)
            assert len(info.pictures) == 1 and info.pictures[0].data == cover_path.read_bytes()
            assert info.duration_s == pytest.approx(EXPECTED[kind][3], rel=0.1)
        removed = normal_changes({"comment": "", "lyrics": None})
        write_tags(target, removed, remove_cover=True, backend=backend)
        info = read_audio_info(target, "pure")
        assert "comment" not in info.tags and "lyrics" not in info.tags and not info.pictures, (kind, backend)
        assert info.tags["title"] == ["Nuovo ✓"]


def test_pure_writers_keep_the_audio_bytes(tmp_path):
    from engine.formats.audio import id3

    mp3 = samples.mp3_file(tmp_path / "a.mp3")
    original = mp3.read_bytes()
    audio_before = original[id3.tag_size_at(original[:10]):-128]
    write_tags(mp3, normal_changes({"title": "X"}), backend="pure")
    data = mp3.read_bytes()
    assert data[id3.tag_size_at(data[:10]):-128] == audio_before
    assert id3.parse_v1(data[-128:])["title"] == ["X"]                  # the ID3v1 tag follows
    flac = samples.flac_file(tmp_path / "a.flac")
    tail = flac.read_bytes()[-2002:]
    write_tags(flac, normal_changes({"album": "Y"}), backend="pure")
    assert flac.read_bytes().endswith(tail)


def test_ogg_rewrite_keeps_valid_pages(tmp_path):
    from engine.formats.audio.ogg import ogg_crc, pages

    path = samples.ogg_file(tmp_path / "a.ogg")
    write_tags(path, normal_changes({"lyrics": "x" * 70000}), backend="pure")      # spans several pages
    data = path.read_bytes()
    sequence = []
    for page in pages(data):
        raw = bytearray(data[page.offset:page.offset + page.size])
        stored = int.from_bytes(raw[22:26], "little")
        raw[22:26] = b"\0\0\0\0"
        assert ogg_crc(bytes(raw)) == stored
        sequence.append(page.sequence)
    assert sequence == list(range(len(sequence))) and len(sequence) > 5
    assert read_audio_info(path, "auto").tags["lyrics"] == ["x" * 70000]


def test_mp4_needs_mutagen_to_write_and_bad_keys_are_refused(tmp_path):
    fake = tmp_path / "a.m4a"
    fake.write_bytes(b"\0\0\0\x18ftypM4A \0\0\0\0M4A isom" + b"\0" * 32)
    with pytest.raises(AudioError, match="only through mutagen"):
        write_tags(fake, normal_changes({"title": "x"}), backend="pure")
    with pytest.raises(AudioError, match="unknown tag"):
        normal_changes({"colour": "red"})
    with pytest.raises(AudioError, match="number"):
        normal_changes({"track": "two"})


def test_damaged_files_raise_audio_error(tmp_path):
    broken = tmp_path / "b.flac"
    broken.write_bytes(b"fLaC\x00\x00\x00\x22" + b"\x01" * 10)
    with pytest.raises(AudioError):
        read_audio_info(broken, "pure")
    junk = tmp_path / "b.ogg"
    junk.write_bytes(b"OggS" + b"\xff" * 40)
    with pytest.raises(AudioError):
        read_audio_info(junk, "pure")


# --------------------------------------------------------------------------- #
# Tracker modules
# --------------------------------------------------------------------------- #

def test_tracker_modules(tmp_path):
    from engine.formats.audio.tracker import read_module

    mod = read_module(samples.mod_file(tmp_path / "a.mod"))
    assert (mod.format, mod.title, mod.channels, mod.orders, mod.patterns) == ("ProTracker MOD", "Test Module", 4,
                                                                                [0, 1], 2)
    assert [s.name for s in mod.samples if s.name] == ["Hello world", "greetings"]
    assert mod.duration_s == pytest.approx(96 * 0.12) and not mod.loops               # break at row 31 of pattern 1
    looping = read_module(samples.mod_file(tmp_path / "loop.mod", loop=True))
    assert looping.loops and looping.duration_s == pytest.approx(96 * 0.12)
    xm = read_module(samples.xm_file(tmp_path / "a.xm"))
    assert (xm.title, xm.channels, xm.tracker) == ("XM Song", 2, "FastTracker v2.00")
    assert [i.name for i in xm.instruments] == ["Lead"] and xm.samples[0].name == "lead sample"
    assert xm.samples[0].bits == 16 and xm.duration_s == pytest.approx(32 * 3 * 2.5 / 125)
    s3m = read_module(samples.s3m_file(tmp_path / "a.s3m"))
    assert (s3m.title, s3m.channels, s3m.orders) == ("S3M Song", 4, [0])
    assert s3m.samples[0].name == "Grand piano" and s3m.samples[0].rate_hz == 8363
    assert s3m.duration_s == pytest.approx(64 * 3 * 2.5 / 150)
    it = read_module(samples.it_file(tmp_path / "a.it"))
    assert (it.title, it.channels, it.message) == ("IT Song", 1, "Hello from the\nIT message")
    assert it.samples[0].name == "Bass" and it.samples[0].bits == 16 and it.samples[0].loop
    assert it.duration_s == pytest.approx(64 * 4 * 2.5 / 125)


def test_go_mod_and_text_are_not_modules(tmp_path):
    go = tmp_path / "go.mod"
    go.write_text("module example.com/x\n\ngo 1.22\n" + "require example.com/y v1.0.0\n" * 40)
    assert not is_tracker_file(go) and audio_family(go) is None
    tiny = tmp_path / "tiny.xm"
    tiny.write_bytes(b"not a module")
    assert not is_tracker_file(tiny)


# --------------------------------------------------------------------------- #
# Playlists and cue sheets
# --------------------------------------------------------------------------- #

CUE = '''REM GENRE Jazz
REM DATE 1959
PERFORMER "Quartet"
TITLE "Live Album"
FILE "album.wav" WAVE
  TRACK 01 AUDIO
    TITLE "Opening"
    INDEX 01 00:00:00
  TRACK 02 AUDIO
    TITLE "Ballad"
    PERFORMER "Guest"
    ISRC USAAA0000001
    INDEX 00 00:00:30
    INDEX 01 00:00:37
'''


def test_cue_sheet_read_and_lengths(tmp_path):
    from engine.formats.audio.describe import describe_playlist
    from engine.formats.audio.playlists import complete_cue_lengths, read_playlist

    samples.wav_file(tmp_path / "album.wav", seconds=2.0)
    cue = tmp_path / "album.cue"
    cue.write_text(CUE)
    playlist = read_playlist(cue)
    assert (playlist.title, playlist.performer, playlist.remarks["GENRE"]) == ("Live Album", "Quartet", "Jazz")
    first, second = playlist.entries
    assert (first.title, first.artist, first.start_s) == ("Opening", "Quartet", 0.0)
    assert second.artist == "Guest" and second.start_s == pytest.approx(37 / 75)
    assert first.duration_s == pytest.approx(37 / 75) and second.extra["ISRC"] == "USAAA0000001"
    complete_cue_lengths(playlist, tmp_path, lambda p: read_audio_info(p).duration_s)
    assert second.duration_s == pytest.approx(2.0 - 37 / 75)
    text = describe_playlist(playlist, cue)
    assert "02. Guest - Ballad - starts 00:00:37" in text and "Files: album.wav" in text


def test_playlists_round_trip(tmp_path):
    from engine.formats.audio.playlists import Entry, Playlist, read_playlist, write_cue, write_m3u, write_pls

    (tmp_path / "one.mp3").write_bytes(b"x")
    playlist = Playlist("new", title="Mix", entries=[Entry("one.mp3", "First", "A", 61.0),
                                                     Entry("http://radio.example/stream", "Radio"),
                                                     Entry("missing.flac", "Gone", "", None)])
    for writer, suffix in ((write_m3u, ".m3u8"), (write_pls, ".pls")):
        path = tmp_path / f"mix{suffix}"
        path.write_text(writer(playlist), encoding="utf-8")
        back = read_playlist(path)
        assert [e.location for e in back.entries] == ["one.mp3", "http://radio.example/stream", "missing.flac"]
        assert back.entries[0].duration_s == 61 and back.entries[1].is_url
    m3u = read_playlist(tmp_path / "mix.m3u8")
    assert m3u.title == "Mix" and (m3u.entries[0].artist, m3u.entries[0].title) == ("A", "First")
    from engine.formats.audio.describe import describe_playlist

    text = describe_playlist(m3u, tmp_path / "mix.m3u8")
    assert "1 local entries not found" in text and "1 entries are URLs" in text
    cue = tmp_path / "out.cue"
    cue.write_text(write_cue(Playlist("new", title="T", entries=[Entry("a.wav", "x"), Entry("b.wav", "y")])))
    tracks = read_playlist(cue).entries
    assert [(t.file, t.title, t.start_s) for t in tracks] == [("a.wav", "x", 0.0), ("b.wav", "y", 0.0)]


# --------------------------------------------------------------------------- #
# Samples and pictures
# --------------------------------------------------------------------------- #

def test_wav_and_aiff_decoded_without_ffmpeg_and_pictures(tmp_path):
    from PIL import Image

    from engine.formats.audio.decode import decode
    from engine.formats.audio.images import spectrogram, waveform

    wav = samples.wav_file(tmp_path / "a.wav", seconds=2.0, rate=8000, frequency=1000.0)
    signal = decode(wav, max_samples=4000, ffmpeg=None)
    assert signal.decoder == "CarlEgid" and signal.samples.size == 4000 and signal.rate == pytest.approx(2000)
    full = decode(wav, ffmpeg=None)
    assert full.rate == 8000 and abs(float(full.samples.max()) - 0.5) < 0.01
    levels = waveform(full.samples, full.rate, tmp_path / "w.png", 600, 200, "a.wav")
    assert levels["peak"] == pytest.approx(0.5, abs=0.01)
    result = spectrogram(full.samples, full.rate, tmp_path / "s.png", 600, 300)
    assert result["dominant_hz"] == pytest.approx(1000, abs=10)
    assert Image.open(tmp_path / "w.png").size == (600, 200) and Image.open(tmp_path / "s.png").size == (600, 300)
    aiff = decode(samples.aiff_file(tmp_path / "a.aiff"), ffmpeg=None)
    assert abs(float(aiff.samples.max()) - 0.25) < 0.01
    with pytest.raises(AudioError, match="needs ffmpeg"):
        decode(samples.flac_file(tmp_path / "a.flac"), ffmpeg=None)


@needs_ffmpeg
def test_ffmpeg_conversion_and_decoding(tmp_path):
    from engine.formats.audio.decode import decode
    from engine.formats.audio.ffmpeg import convert, convert_command

    wav = samples.wav_file(tmp_path / "a.wav", seconds=2.0, rate=8000)
    ffmpeg = shutil.which("ffmpeg")
    target = tmp_path / "a.flac"
    convert(ffmpeg, wav, target, "flac", {"start": "0.5", "end": "1.5"}, 120)
    info = read_audio_info(target)
    assert info.format == "FLAC" and info.duration_s == pytest.approx(1.0, abs=0.05)
    assert info.tags["title"] == ["Wave Title"]                                 # tags kept
    with pytest.raises(AudioError, match="not overwritten"):
        convert(ffmpeg, wav, target, "flac", {}, 120)
    mp3 = tmp_path / "b.mp3"
    convert(ffmpeg, wav, mp3, "mp3", {"bitrate_kbps": 96, "channels": 1}, 120)
    assert read_audio_info(mp3).format == "MP3"
    assert decode(mp3, ffmpeg=ffmpeg).decoder == "ffmpeg"
    command = convert_command(ffmpeg, wav, tmp_path / "c.wav", "wav", {"bit_depth": 24, "normalize": True})
    assert "pcm_s24le" in command and any(part.startswith("loudnorm") for part in command)
    with pytest.raises(AudioError, match="end must come after start"):
        convert_command(ffmpeg, wav, tmp_path / "d.mp3", "mp3", {"start": 5, "end": 2})


def _probe(path: Path) -> dict:
    """ffprobe's own reading of a file (the independent reader): rate, channels, duration, tags."""
    import json
    import subprocess

    done = subprocess.run([shutil.which("ffprobe"), "-v", "error", "-show_streams", "-show_format", "-of", "json",
                           str(path)], capture_output=True, text=True, timeout=60, check=True)
    data = json.loads(done.stdout)
    stream = next(s for s in data["streams"] if s.get("codec_type") == "audio")
    found = {**(stream.get("tags") or {}), **(data["format"].get("tags") or {})}      # Ogg keeps them per stream
    tags = {key.lower(): value for key, value in found.items()}
    return {"rate": int(stream["sample_rate"]), "channels": int(stream["channels"]),
            "duration": float(data["format"]["duration"]), "tags": tags}


@pytest.mark.skipif(shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None, reason="ffmpeg not installed")
@pytest.mark.parametrize("target, options, rate, channels", [
    ("same.flac", {}, 8000, 1),
    ("resampled.flac", {"sample_rate": 16000}, 16000, 1),
    ("stereo.ogg", {"channels": 2, "sample_rate": 44100}, 44100, 2),
    ("mono.mp3", {"bitrate_kbps": 96, "channels": 1, "sample_rate": 22050}, 22050, 1),
])
def test_a_conversion_keeps_or_sets_rate_channels_duration_and_tags(tmp_path, target, options, rate, channels):
    """F099: after a conversion the sample rate, channels, duration and the title are what was asked or kept, as
    CarlEgid reads them and as ffprobe (an independent reader) reads them."""
    from engine.formats.audio.ffmpeg import convert

    wav = samples.wav_file(tmp_path / "a.wav", seconds=2.0, rate=8000)
    out = tmp_path / target
    convert(shutil.which("ffmpeg"), wav, out, out.suffix[1:], options, 120)
    probed, info = _probe(out), read_audio_info(out)
    assert (probed["rate"], probed["channels"]) == (rate, channels)
    assert (info.sample_rate, info.channels) == (rate, channels)
    assert probed["duration"] == pytest.approx(2.0, abs=0.08) and info.duration_s == pytest.approx(2.0, abs=0.08)
    assert probed["tags"].get("title") == "Wave Title" and info.tags["title"] == ["Wave Title"]
