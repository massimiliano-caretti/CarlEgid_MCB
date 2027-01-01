"""
The wake word "ehi carlegid" is listened for with words of the Vosk vocabulary (T19's first use: the small Italian
model drops "carlegid" from the grammar, so the default wake word was never heard).
"""

from __future__ import annotations

import json
import sys
import types
from pathlib import Path

from engine.assistant.speech import wake_word
from engine.assistant.speech.wake_word import WakeWordDetector, heard, spoken_form


def test_the_name_outside_the_vocabulary_is_spoken_as_vocabulary_words():
    assert spoken_form("Ehi  CarlEgid") == "ehi carlo egidio"
    assert spoken_form("hey carlegid") == "hey carlo egidio"
    assert spoken_form("ok computer") == "ok computer"                      # other wake words unchanged


def test_the_grammar_and_the_match_use_the_spoken_form(monkeypatch, tmp_path: Path):
    grammars = []

    class Recognizer:
        def __init__(self, model, rate, grammar):
            grammars.append(json.loads(grammar))

        def SetWords(self, on):
            pass

    monkeypatch.setitem(sys.modules, "vosk", types.SimpleNamespace(KaldiRecognizer=Recognizer, Model=object,
                                                                    SetLogLevel=lambda level: None))
    detector = WakeWordDetector(tmp_path, ["ehi carlegid", "hey carlegid", "Ehi CarlEgid"])
    detector._model = object()                                              # no model is loaded in a unit test
    detector.new_recognizer()
    assert grammars == [["ehi carlo egidio", "hey carlo egidio", "[unk]"]]  # duplicates dropped, no unknown word
    said = [{"word": "ehi", "conf": 0.9}, {"word": "carlo", "conf": 0.9}, {"word": "egidio", "conf": 0.8}]
    assert heard(said, detector._wake_words)
    assert not heard(said[1:], detector._wake_words)                        # the name alone is no call
    assert wake_word.MIN_CONFIDENCE == 0.6                                   # the measured threshold is unchanged
