"""
Wake word recognition ("Ehi CarlEgid": speech.wake_words) with Vosk, running locally.

The browser sends 16-bit mono PCM audio at 16 kHz; the recognizer works with a
grammar reduced to the wake word alone (plus everything else as
"[unk]"), so it is light and does not transcribe conversations. To avoid false
alarms only a final recognition with enough confidence is accepted. A wake word may be a phrase ("ehi <name>"): its
words must be recognised one after the other, each with enough confidence.

A Vosk grammar can only hold words of the model's vocabulary: a word outside it is dropped with a warning, so a wake
word with such a word is never heard. The name "CarlEgid" is outside the small Italian model's vocabulary, so it is
listened for as words of the vocabulary that sound like it (SOUNDS_LIKE; measured 2026-12-01 on Piper speech, Italian
and English voices: "ehi carlegid" heard 0 times of 6, "ehi carlo egidio" 5 of 6, 2 false wakes of 9 other sentences,
both near-homophones; docs/research/2026-12-01-ui_web-first-use.md).
"""

from __future__ import annotations

import json
import logging
import threading
from pathlib import Path

logger = logging.getLogger(__name__)

SAMPLE_RATE = 16000
MIN_CONFIDENCE = 0.6
# A word of a wake word -> the vocabulary words Vosk is listening for in its place
SOUNDS_LIKE = {"carlegid": "carlo egidio"}


def spoken_form(phrase: str) -> str:
    """The wake word as the recognizer hears it: lower case, single spaces, SOUNDS_LIKE words replaced."""
    return " ".join(SOUNDS_LIKE.get(word, word) for word in phrase.lower().split())


class WakeWordDetector:
    def __init__(self, model_path: Path, wake_words: list[str]):
        self._model_path = model_path
        self._wake_words = list(dict.fromkeys(spoken_form(w) for w in wake_words if w.strip()))
        self._model = None
        self._lock = threading.Lock()

    @property
    def available(self) -> bool:
        return self._model_path.exists()

    def _load_model(self):
        with self._lock:
            if self._model is None:
                from vosk import Model, SetLogLevel

                SetLogLevel(-1)
                logger.info("Loading the Vosk model for the wake word: %s", self._model_path)
                self._model = Model(str(self._model_path))
        return self._model

    def new_recognizer(self):
        """Recognizer for a single listening session (one per connection)."""
        from vosk import KaldiRecognizer

        grammar = json.dumps(self._wake_words + ["[unk]"])
        recognizer = KaldiRecognizer(self._load_model(), SAMPLE_RATE, grammar)
        recognizer.SetWords(True)
        return recognizer

    def detect(self, recognizer, audio: bytes) -> bool:
        """Processes an audio block; True if the wake word was spoken."""
        if not recognizer.AcceptWaveform(audio):
            return False
        result = json.loads(recognizer.Result())
        return heard(result.get("result", []), self._wake_words)


def heard(words: list[dict], wake_words: list[str]) -> bool:
    """Whether one of the wake words (a word or a phrase) is among the recognised words, every word of it in a row
    and each with at least MIN_CONFIDENCE."""
    sure = [str(word.get("word") or "") if word.get("conf", 0) >= MIN_CONFIDENCE else "" for word in words]
    for phrase in wake_words:
        parts = phrase.split()
        if parts and any(sure[start:start + len(parts)] == parts for start in range(len(sure) - len(parts) + 1)):
            return True
    return False
