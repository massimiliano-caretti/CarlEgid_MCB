"""
A Piper voice tells when it says each phoneme (engine/assistant/speech/piper_alignment.py): its patched copy made once
by the voice environment (never the original file), reused afterwards, nothing when it cannot be made; the alignments
become the lip-sync's phoneme timings, the pitch shift applied to them too.
"""

from __future__ import annotations

import io
import wave
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.assistant.speech import piper_alignment
from engine.assistant.speech import text_to_speech as tts_module
from engine.core.settings import SpeechSettings


def test_alignments_become_phoneme_timings():
    found = piper_alignment.timings([SimpleNamespace(phoneme="^", num_samples=2205),
                                     SimpleNamespace(phoneme="m", num_samples=1102.5),
                                     SimpleNamespace(phoneme="aː", num_samples=4410)], 22050)
    assert found["phonemes"] == " maː" and found["durations"] == pytest.approx([0.1, 0.05, 0.2, 0.0])
    assert found["start"] == -piper_alignment.AUDIO_AHEAD_S
    assert piper_alignment.timings([], 22050) is None


def test_the_patched_copy_is_made_once_and_never_over_the_original(tmp_path, monkeypatch):
    model = tmp_path / "voices" / "it_IT-paola-medium.onnx"
    model.parent.mkdir()
    model.write_bytes(b"model")
    (tmp_path / "voices" / "it_IT-paola-medium.onnx.json").write_text("{}", encoding="utf-8")
    python = tmp_path / "python"
    python.write_text("", encoding="utf-8")
    patch = tmp_path / "patch.py"
    patch.write_text("", encoding="utf-8")
    runs = []

    def run(command, **kwargs):
        runs.append(command)
        Path(command[-1]).write_bytes(b"patched")
        return SimpleNamespace(returncode=0, stderr="")
    monkeypatch.setattr(piper_alignment, "_patch_module", lambda: patch)
    monkeypatch.setattr(piper_alignment.subprocess, "run", run)
    cache = tmp_path / "cache"
    copy = piper_alignment.aligned_copy(model, cache, python)
    assert copy is not None and copy.parent == cache and copy.read_bytes() == b"patched"
    assert copy.with_name(copy.name + ".json").is_file() and model.read_bytes() == b"model"
    assert piper_alignment.aligned_copy(model, cache, python) == copy and len(runs) == 1     # made once
    assert piper_alignment.aligned_copy(tmp_path / "none.onnx", cache, python) is None
    assert piper_alignment.aligned_copy(model, tmp_path / "other", tmp_path / "no-python") is None


def _wav(rate=22050):
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b"\x00\x00" * rate)
    return buffer.getvalue()


class AlignedVoice:
    config = SimpleNamespace(sample_rate=22050, length_scale=1.0)

    def synthesize_wav(self, text, wav_file, syn_config=None, include_alignments=False):
        wav_file.setnchannels(1)
        wav_file.setsampwidth(2)
        wav_file.setframerate(22050)
        wav_file.writeframes(b"\x00\x00" * 22050)
        return [SimpleNamespace(phoneme="a", num_samples=22050)] if include_alignments else None


def test_with_timings_asked_piper_speaks_from_its_aligned_copy(tmp_path, monkeypatch):
    from engine.integrations.lipsync import store

    noted = []
    monkeypatch.setattr(store, "note_timings", lambda wav, timings: noted.append(timings))
    voice_file = tmp_path / "paola.onnx"
    voice_file.write_bytes(b"x")
    tts = tts_module.TextToSpeech(SpeechSettings(tts_voices={"paola": voice_file}, kokoro_voices={}),
                                  aligned_dir=tmp_path / "aligned")
    monkeypatch.setattr(tts, "_aligned_voice", lambda name: AlignedVoice())
    monkeypatch.setattr(tts, "_load_voice", lambda name: pytest.fail("the plain voice is not needed"))
    tts.synthesize("Ciao.", "paola", pitch=1.25, phoneme_timings=True)
    assert noted[-1]["phonemes"] == "a" and noted[-1]["durations"] == pytest.approx([0.8])     # 1 s, 1.25x faster
    plain = tts_module.TextToSpeech(SpeechSettings(tts_voices={"paola": voice_file}, kokoro_voices={}))
    assert plain._aligned_voice("paola") is None                                            # no folder: as before


def test_every_voice_s_copy_is_prepared_ahead_at_the_lowest_priority_in_the_background(tmp_path, monkeypatch):
    """The owner, 2026-11-16: the Piper copies made at the engine's start, never blocking it, low priority, cached."""
    voices = tmp_path / "voices"
    voices.mkdir()
    models = []
    for name in ("it_IT-paola-medium", "it_IT-riccardo-x_low"):
        (voices / f"{name}.onnx").write_bytes(b"model")
        (voices / f"{name}.onnx.json").write_text("{}", encoding="utf-8")
        models.append(voices / f"{name}.onnx")
    python = tmp_path / "python"
    python.write_text("", encoding="utf-8")
    runs = []

    def run(command, **kwargs):
        runs.append(command)
        Path(command[-1]).write_bytes(b"patched")
        return SimpleNamespace(returncode=0, stderr="")
    monkeypatch.setattr(piper_alignment, "_patch_module", lambda: tmp_path / "patch.py")
    monkeypatch.setattr(piper_alignment.subprocess, "run", run)
    monkeypatch.setattr(piper_alignment.sys, "platform", "linux")
    monkeypatch.setattr(piper_alignment.shutil, "which", lambda name: "/usr/bin/nice" if name == "nice" else None)
    thread = piper_alignment.start_preparing([*models, tmp_path / "missing.onnx"], tmp_path / "cache", python)
    thread.join(5)
    assert len(runs) == 2 and all(command[:3] == ["/usr/bin/nice", "-n", "19"] for command in runs)
    assert piper_alignment.prepare(models, tmp_path / "cache", python) == 2 and len(runs) == 2     # cached
    assert piper_alignment.start_preparing([tmp_path / "missing.onnx"], tmp_path / "cache", python) is None
    speech = tts_module.TextToSpeech(SpeechSettings(tts_voices={"paola": models[0]}), aligned_dir=None)
    assert speech.prepare_aligned() is None                                     # no cache folder: nothing made
