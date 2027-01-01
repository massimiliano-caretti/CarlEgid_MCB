"""The scoring of scripts/bench/stt_compare.py (speech-to-text engines compared): normalisation, WER and CER."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import numpy as np

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "bench" / "stt_compare.py"


def bench():
    spec = importlib.util.spec_from_file_location("stt_compare", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_normalisation_keeps_accents_and_splits_apostrophes():
    module = bench()
    assert module.normalise("Perché l'olio d’oliva, oggi?") == "perché l olio d oliva oggi"


def test_error_rates_over_the_set():
    module = bench()
    assert module.error_rates([("ciao mondo", "Ciao, mondo!")]) == (0.0, 0.0)
    wer, cer = module.error_rates([("il treno parte", "il treno"), ("buongiorno a tutti", "buongiorno a tutti")])
    assert wer == 1 / 6 and 0 < cer < 0.3
    assert module.distance(list("abc"), list("abd")) == 1


def test_a_set_folder_pairs_audio_and_text(tmp_path, monkeypatch):
    module = bench()
    from engine.assistant.speech import speech_to_text

    monkeypatch.setattr(speech_to_text, "decode_audio", lambda data: np.zeros(1600, dtype=np.float32))
    (tmp_path / "a.wav").write_bytes(b"x")
    (tmp_path / "a.txt").write_text("Ciao.\n", encoding="utf-8")
    (tmp_path / "b.wav").write_bytes(b"x")                       # no transcript: left out
    assert [(stem, text) for stem, _, text in module.load_set(tmp_path)] == [("a", "Ciao.")]
