"""P2-6: the fast speech model and the Piper voices are freed when idle, never while in use; preload before dictation."""

from __future__ import annotations

import time
from types import SimpleNamespace

from engine.assistant.speech.speech_to_text import SpeechToText
from engine.assistant.speech.text_to_speech import TextToSpeech


def _settings(**values):
    base = dict(stt_model="small", stt_model_fast="", stt_device="cpu", stt_compute_type="int8", stt_language="",
                stt_fast_idle_s=900, tts_idle_s=900, tts_voices={}, tts_default_voice="x")
    return SimpleNamespace(**{**base, **values})


def test_the_fast_model_is_freed_only_when_idle_and_unused():
    stt = SpeechToText(_settings(stt_fast_idle_s=60))
    stt._model = object()
    stt._fast_used = time.monotonic()
    stt._fast_idle_check()                              # used a moment ago: kept, looked at again later
    assert stt._model is not None and stt._fast_timer is not None
    stt._fast_timer.cancel()
    stt._fast_timer, stt._fast_used, stt._fast_users = None, time.monotonic() - 120, 1
    stt._fast_idle_check()                              # idle for long but transcribing now: kept
    assert stt._model is not None
    stt._fast_timer.cancel()
    stt._fast_timer, stt._fast_users = None, 0
    stt._fast_idle_check()
    assert stt._model is None and stt.release_fast() == 0


def test_preload_loads_the_model_and_arms_the_idle_timer(monkeypatch):
    stt = SpeechToText(_settings())
    monkeypatch.setattr(stt, "_load_model", lambda: setattr(stt, "_model", object()) or stt._model)
    assert stt.preload() is True and stt._fast_timer is not None
    stt._fast_timer.cancel()
    missing = SpeechToText(_settings())

    def not_on_disk():
        raise RuntimeError("not on disk")
    monkeypatch.setattr(missing, "_load_model", not_on_disk)
    assert missing.preload() is False and missing._fast_timer is None      # a missing model never raises


def test_idle_voices_are_freed_the_recent_one_kept():
    tts = TextToSpeech(_settings(tts_idle_s=60))
    now = time.monotonic()
    tts._voices = {"old": object(), "new": object()}
    tts._used = {"old": now - 120, "new": now}
    tts._idle_check()
    assert list(tts._voices) == ["new"] and tts._timer is not None
    tts._timer.cancel()
    assert tts.release_voices() == 1 and tts._voices == {}
