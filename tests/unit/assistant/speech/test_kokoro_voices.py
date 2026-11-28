"""Kokoro voices next to the Piper ones (engine/assistant/speech/kokoro_voice.py): offered only when installed, spoken
by the worker with the voice's code and the tempo, the pitch applied like Piper's; the worker protocol itself."""

from __future__ import annotations

import io
import sys
import textwrap
import wave
from types import SimpleNamespace

import pytest

from engine.assistant.speech import text_to_speech as tts_module
from engine.assistant.speech.kokoro_voice import KokoroError, KokoroWorker
from engine.core.settings import SpeechSettings


def _wav(seconds: float = 0.5, rate: int = 24000) -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b"\x00\x00" * int(seconds * rate))
    return buffer.getvalue()


class FakeWorker:
    installed = True

    def __init__(self):
        self.calls = []

    def synthesize(self, text, code, speed=1.0):
        self.calls.append((text, code, speed))
        return _wav()

    def stop(self):
        self.calls.append("stopped")


def _tts(installed=True):
    tts = tts_module.TextToSpeech(SpeechSettings(tts_voices={}, kokoro_voices={"sara": "if_sara"}))
    worker = FakeWorker()
    worker.installed = installed
    tts._kokoro_worker = worker
    return tts, worker


def test_kokoro_voices_are_offered_and_spoken_when_installed():
    tts, worker = _tts()
    assert tts.available_voices() == ["sara"] and tts.resolve_voice("sara") == "sara"
    wav = tts.synthesize("Ciao **MainProfile**, vuoi la schedina?", "sara")
    assert worker.calls == [("Ciao MainProfile, vuoi la schedina?", "if_sara", 1.0)]        # Markdown cleaned
    assert tts._voice_language("sara") == "it"
    higher = tts.synthesize("Più acuta.", "sara", speed=1.2, pitch=1.1)
    with wave.open(io.BytesIO(higher)) as w:
        assert w.getframerate() == round(24000 * 1.1)                              # the pitch shift
    assert worker.calls[-1][2] == pytest.approx(1.2 / 1.1)                          # its tempo compensated
    tts.release_voices()
    assert worker.calls[-1] == "stopped"


def test_without_kokoro_the_voice_falls_back_to_the_default():
    tts, _ = _tts(installed=False)
    assert tts.available_voices() == [] and tts.resolve_voice("sara") == tts._settings.tts_default_voice


def test_the_worker_protocol(tmp_path):
    helper = tmp_path / "fake_kokoro.py"
    helper.write_text(textwrap.dedent('''
        import json, sys, wave
        print("library noise"); print('@@RESULT {"ready": true}', flush=True)
        for line in sys.stdin:
            r = json.loads(line)
            if r["voice"] == "bad":
                print('@@RESULT {"ok": false, "error": "unknown voice"}', flush=True); continue
            with wave.open(r["output"], "wb") as w:
                w.setnchannels(1); w.setsampwidth(2); w.setframerate(24000); w.writeframes(b"\\x00\\x00" * 240)
            print('@@RESULT {"ok": true}', flush=True)
    '''))
    worker = KokoroWorker(sys.executable, helper, idle_s=0)
    worker._installed = True
    try:
        assert worker.synthesize("ciao", "if_sara").startswith(b"RIFF")
        with pytest.raises(KokoroError, match="unknown voice"):
            worker.synthesize("ciao", "bad")
        assert worker.synthesize("di nuovo", "if_sara").startswith(b"RIFF")         # still alive after an error
    finally:
        worker.stop()
    missing = KokoroWorker(tmp_path / "no_python", helper)
    assert not missing.installed
    with pytest.raises(KokoroError):
        missing.synthesize("ciao", "if_sara")


class TimedWorker(FakeWorker):
    def synthesize_timed(self, text, code, speed=1.0, timings=False):
        self.calls.append(("timed", text, timings))
        return _wav(), {"phonemes": " ab ", "durations": [0.1, 0.2, 0.3, 0.1], "start": -0.065}


def test_a_kokoro_voice_tells_its_phonemes_timings_for_the_avatars_mouth(monkeypatch):
    from engine.integrations.lipsync import store

    noted = []
    monkeypatch.setattr(store, "note_timings", lambda wav, timings: noted.append(timings))
    tts, _ = _tts()
    tts._kokoro_worker = worker = TimedWorker()
    tts.synthesize("Ciao.", "sara")
    assert worker.calls[-1] == ("Ciao.", "if_sara", 1.0) and not noted               # not asked: as before
    tts.synthesize("Ciao.", "sara", pitch=1.25, phoneme_timings=True)
    assert worker.calls[-1] == ("timed", "Ciao.", True)
    assert noted[-1]["durations"] == pytest.approx([0.08, 0.16, 0.24, 0.08])          # the pitch shift: 1.25x faster
    assert noted[-1]["start"] == pytest.approx(-0.052)


def test_the_kokoro_helper_writes_each_phonemes_seconds(tmp_path):
    import importlib.util
    import json

    from engine.assistant.speech import kokoro_voice

    spec = importlib.util.spec_from_file_location("kokoro_tts_helper", kokoro_voice.HELPER)
    helper = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(helper)
    result = SimpleNamespace(phonemes="ma", pred_dur=[12, 2, 4, 3, 1])                 # BOS, m, a, EOS...
    phonemes, seconds = helper._timings(result)
    assert phonemes == " ma " and seconds == pytest.approx([0.3, 0.05, 0.1, 0.1])
    assert helper._timings(SimpleNamespace(phonemes="ma", pred_dur=None)) is None
    path = tmp_path / "speech.wav.json"
    path.write_text(json.dumps({"phonemes": " ma ", "durations": seconds}), encoding="utf-8")
    assert kokoro_voice._read_timings(path)["start"] == -kokoro_voice.AUDIO_AHEAD_S
    path.write_text(json.dumps({"phonemes": " ma", "durations": seconds}), encoding="utf-8")
    assert kokoro_voice._read_timings(path) is None and kokoro_voice._read_timings(tmp_path / "none") is None
