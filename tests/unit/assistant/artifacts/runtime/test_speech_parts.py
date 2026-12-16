"""The parts of the `speech` capability without the engine: the voice catalogue (speech_voices.py) read from what is on
disk, the audio helpers (speech_audio.py: pieces, join, peaks, the sample checks)."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from engine.assistant.artifacts.runtime import speech_audio as audio
from engine.assistant.artifacts.runtime import speech_voices as catalogue
from engine.assistant.artifacts.runtime.access import RuntimeRefused


def _tone(seconds, rate=24000, level=0.3):
    times = np.arange(int(seconds * rate)) / rate
    return audio.encode((level * np.sin(2 * np.pi * 220 * times)).astype(np.float32), rate)


def test_kokoro_voices_come_from_the_local_cache(tmp_path):
    voices = tmp_path / catalogue.KOKORO_REPO_FOLDER / "snapshots" / "abc" / "voices"
    voices.mkdir(parents=True)
    for code in ("if_sara", "am_adam", "zz_bad", "x"):
        (voices / f"{code}.pt").write_bytes(b"")
    assert catalogue.kokoro_cached_codes([tmp_path]) == ["am_adam", "if_sara"]
    found = catalogue.kokoro_voices({"sara": "if_sara"}, ["am_adam", "if_sara"], installed=True)
    assert [(v.id, v.name, v.language, v.gender) for v in found] == [("kokoro:am_adam", "Adam", "en", "male"),
                                                                     ("kokoro:if_sara", "Sara", "it", "female")]
    assert catalogue.kokoro_voices({}, ["if_sara"], installed=False) == []


def test_catalog_order_and_find(tmp_path, monkeypatch):
    onnx = tmp_path / "it_IT-paola-medium.onnx"
    onnx.write_bytes(b"")
    settings = SimpleNamespace(tts_voices={"paola": onnx, "gone": tmp_path / "missing.onnx"},
                               kokoro_voices={"sara": "if_sara"})
    monkeypatch.setattr(catalogue, "kokoro_cached_codes", lambda roots=None: ["af_heart", "if_sara"])
    voices = catalogue.catalog(settings, tmp_path, None, cloned=True, kokoro_installed=True)
    assert [v.id for v in voices] == ["piper:paola", "kokoro:if_sara", "kokoro:af_heart"]
    assert catalogue.find(voices, "Sara").id == "kokoro:if_sara"
    assert catalogue.find(voices, "if_sara").id == "kokoro:if_sara"
    assert catalogue.find(voices, "PAOLA").id == "piper:paola" and catalogue.find(voices, "x") is None
    assert "code" not in voices[0].public() and "Paola" not in voices[0].preview          # a voice names no one


def test_pieces_join_and_peaks():
    parts = audio.pieces("Uno. Due!\n\nTre?")
    assert [p for p, _ in parts] == ["Uno. Due!", "Tre?"] and parts[0][1] == audio.PARAGRAPH_PAUSE_S
    joined = audio.join([_tone(0.5), _tone(0.5, rate=22050)], [0.25])
    duration, rate = audio.info(joined)
    assert rate == 24000 and abs(duration - 1.25) < 0.01
    shape = audio.peaks(joined, 50)
    assert len(shape) == 50 and max(shape) == 1.0 and min(shape) == 0.0


def test_paragraph_spans_and_a_splice_keep_the_rest():
    wavs, pauses = [_tone(0.5), _tone(0.3), _tone(0.4)], [audio.SENTENCE_PAUSE_S, audio.PARAGRAPH_PAUSE_S, 0.6]
    assert audio.spans(wavs, pauses) == [[0.0, 1.05], [1.65, 2.05]]          # two sentences, then a paragraph
    joined = audio.join(wavs, pauses)
    spliced, length = audio.splice(joined, 1.65, 2.05, _tone(1.0, rate=22050))
    assert abs(length - 1.0) < 0.001 and abs(audio.info(spliced)[0] - (audio.info(joined)[0] - 0.4 + 1.0)) < 0.002
    before, rate = audio._samples(joined)
    after, _ = audio._samples(spliced)
    assert (after[:int(1.65 * rate)] == before[:int(1.65 * rate)]).all()      # the first paragraph untouched


def test_sample_checks():
    wav, seconds = audio.check_sample("a.wav", "audio/wav", _tone(12.0))
    assert seconds == 12.0 and audio.info(wav)[1] == audio.SAVED_RATE
    for data, kind, status in ((_tone(3.0), "audio/wav", 400), (_tone(8.0, level=0), "audio/wav", 400),
                               (_tone(61.0), "audio/wav", 400), (b"RIFF0000JUNK" * 99, "audio/wav", 415),
                               (b"hello" * 100, "audio/mpeg", 415), (_tone(8.0), "image/png", 415), (b"", "audio/wav", 400)):
        with pytest.raises(RuntimeRefused) as refused:
            audio.check_sample("a", kind, data)
        assert refused.value.status == status, (kind, status, refused.value.message)


@pytest.mark.skipif(audio.ffmpeg() is None, reason="ffmpeg is not installed")
def test_mp3_and_tempo_through_ffmpeg():
    mp3 = audio.to_mp3(_tone(1.0))
    assert mp3 and (mp3.startswith(b"ID3") or mp3[:2] == b"\xff\xfb")
    faster = audio.tempo(_tone(2.0), 2.0)
    assert abs(audio.info(faster)[0] - 1.0) < 0.1
    assert Path(__file__).exists()


def test_float_wavs_of_chatterbox_are_read():
    import struct
    rate, data = 24000, (0.5 * np.sin(np.arange(24000) / 10)).astype("<f4").tobytes()
    head = (b"RIFF" + struct.pack("<I", 36 + len(data)) + b"WAVEfmt " + struct.pack("<IHHIIHH", 16, 3, 1, rate, rate * 4, 4, 32)
            + b"data" + struct.pack("<I", len(data)))
    floats = head + data
    assert audio.info(floats) == (1.0, rate) and max(audio.peaks(floats)) == 1.0
    assert audio.info(audio.join([floats, _tone(1.0)], [0.0]))[0] == 2.0
    with pytest.raises(ValueError):
        audio.info(b"RIFF0000WAVEjunk")


def test_pieces_for_a_saved_voice_are_one_short_sentence_each():
    long = "Una frase, " * 30 + "fine."
    parts = [p for p, _ in audio.pieces("Uno. Due!\n\n" + long, 120)]
    assert parts[:2] == ["Uno.", "Due!"] and all(len(p) <= 120 for p in parts) and "".join(parts[2:]).count(",") == 30


def test_kokoro_languages_needing_an_extra_package_wait_for_it(tmp_path):
    from engine.assistant.artifacts.runtime import speech_voices
    assert speech_voices.kokoro_language_ready("if_sara", [tmp_path])
    assert not speech_voices.kokoro_language_ready("jf_alpha", [tmp_path])
    assert not speech_voices.kokoro_language_ready("zf_xiaobei", [tmp_path])
    (tmp_path / "pyopenjtalk").mkdir()
    assert speech_voices.kokoro_language_ready("jf_alpha", [tmp_path])
    (tmp_path / "ordered_set.py").write_text("")
    assert not speech_voices.kokoro_language_ready("zf_xiaobei", [tmp_path])      # misaki's zh needs pypinyin too
    for name in ("pypinyin", "jieba", "cn2an", "pypinyin_dict"):
        (tmp_path / name).mkdir()
    assert speech_voices.kokoro_language_ready("zf_xiaobei", [tmp_path])


def test_japanese_reads_with_pyopenjtalk_when_cutlet_is_missing(monkeypatch):
    import sys
    import types

    from engine.sandbox.helpers import kokoro_tts

    class Reader:
        def __init__(self, version="cutlet", unk="?"):
            self.version = version
    misaki = types.ModuleType("misaki")
    misaki.ja = types.SimpleNamespace(JAG2P=Reader)
    monkeypatch.setitem(sys.modules, "misaki", misaki)
    monkeypatch.setitem(sys.modules, "fugashi", None)                 # not installed
    assert kokoro_tts.japanese_without_cutlet() and misaki.ja.JAG2P().version == "pyopenjtalk"
    assert kokoro_tts.japanese_without_cutlet() and misaki.ja.JAG2P.__mro__[1] is Reader       # once
