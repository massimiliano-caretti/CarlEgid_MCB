"""
DESK-10's recorded audio fixtures (tests/fixtures/desktop_voice/) and the scripted recogniser that replays what a
speech-to-text model hears in them.

The WAVs are synthetic and licence-clean: a voiced sound (a 120-160 Hz fundamental with its harmonics, shaped into
syllables at about 5 per second) over a quiet room noise, 16 kHz mono 16-bit, deterministic (`python
tests/support/fake_desktop_voice.py` writes them again, byte for byte). Their pauses are where a real utterance
has them, so the REAL endpointer (voice_endpoint.py) finds the onset, the pauses and the end in them; the words are
the script's: ScriptedSTT returns, for an utterance of N seconds, the last text its script hears by N seconds (a
streaming recogniser's partials, then the final), after a delay that stands for the model's work.

  two_phrases.wav   0.25 s room, 1.1 s speech, 0.30 s hesitation (shorter than the endpoint), 0.9 s speech, 0.8 s room
  short_phrase.wav  0.25 s room, 0.9 s speech, 0.8 s room
  one_word.wav      0.25 s room, 0.5 s speech, 0.8 s room
  cough.wav         0.25 s room, 0.25 s burst of noise, 0.8 s room
"""

from __future__ import annotations

import asyncio
import io
import time
import wave
from pathlib import Path

import numpy as np

FOLDER = Path(__file__).resolve().parents[1] / "fixtures" / "desktop_voice"
RATE = 16000
LAYOUTS = {
    "two_phrases.wav": [("room", 0.25), ("voice", 1.1), ("room", 0.30), ("voice", 0.9), ("room", 0.8)],
    "short_phrase.wav": [("room", 0.25), ("voice", 0.9), ("room", 0.8)],
    "one_word.wav": [("room", 0.25), ("voice", 0.5), ("room", 0.8)],
    "cough.wav": [("room", 0.25), ("burst", 0.25), ("room", 0.8)],
}
# What a recogniser hears by each length of the utterance (seconds of audio from its onset)
SCRIPTS = {
    "correction": ("two_phrases.wav", [(0.3, "apri"), (0.7, "apri il documento"), (1.4, "apri il documento anzi"),
                                       (1.9, "apri il documento, anzi quello di ieri")]),
    "sensitive": ("two_phrases.wav", [(0.3, "premi"), (0.6, "premi invio"), (1.4, "premi invio, no anzi"),
                                      (1.9, "premi invio, no anzi premi esc")]),
    "scroll_correction": ("two_phrases.wav", [(0.4, "scorri in basso"), (1.4, "scorri in basso anzi"),
                                              (1.9, "scorri in basso, anzi in alto")]),
    "scroll": ("short_phrase.wav", [(0.3, "scorri"), (0.6, "scorri in basso"), (0.8, "Scorri in basso.")]),
    "new_goal": ("short_phrase.wav", [(0.4, "apri il documento"), (0.8, "Apri il documento di ieri.")]),
    "mail_correction": ("two_phrases.wav", [(0.4, "invia la"), (0.8, "invia la fattura"),
                                            (1.4, "invia la fattura, anzi"),
                                            (1.9, "invia la fattura, anzi cerca bolletta")]),
    "echo": ("short_phrase.wav", [(0.6, "Scorro in basso di cinque scatti.")]),
    "stop": ("one_word.wav", [(0.2, "fer"), (0.4, "Fermati!")]),
    "resume": ("one_word.wav", [(0.4, "Continua.")]),
    "cough": ("cough.wav", [(0.0, "")]),
}


def _segment(kind: str, seconds: float, rng: np.random.Generator) -> np.ndarray:
    count = int(round(seconds * RATE))
    t = np.arange(count) / RATE
    room = rng.normal(0.0, 0.003, count)
    if kind == "room":
        return room
    if kind == "burst":
        envelope = np.exp(-t * 18.0)
        return room + rng.normal(0.0, 0.22, count) * envelope
    pitch = 140.0 + 20.0 * np.sin(2 * np.pi * 0.7 * t) + rng.normal(0.0, 0.5, count).cumsum() / RATE
    phase = 2 * np.pi * np.cumsum(pitch) / RATE
    voice = sum(np.sin(phase * harmonic) / harmonic for harmonic in range(1, 9))
    syllables = 0.35 + 0.65 * np.abs(np.sin(np.pi * 5.0 * t))
    edges = np.minimum(1.0, np.minimum(t, seconds - t) / 0.03)
    return room + 0.12 * voice * syllables * edges


def synthesise(name: str) -> bytes:
    rng = np.random.default_rng(sum(map(ord, name)))
    samples = np.concatenate([_segment(kind, seconds, rng) for kind, seconds in LAYOUTS[name]])
    pcm = (np.clip(samples, -1.0, 1.0) * 32767).astype("<i2").tobytes()
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(RATE)
        out.writeframes(pcm)
    return buffer.getvalue()


def samples(name: str) -> np.ndarray:
    """The committed fixture's samples, float in [-1, 1]."""
    with wave.open(str(FOLDER / name), "rb") as source:
        assert source.getframerate() == RATE and source.getnchannels() == 1 and source.getsampwidth() == 2
        data = source.readframes(source.getnframes())
    return np.frombuffer(data, dtype="<i2").astype(np.float32) / 32768.0


def pcm_chunks(name: str, chunk_s: float = 0.02) -> list[bytes]:
    """The fixture as the browser sends it: 16-bit PCM pieces of chunk_s seconds."""
    data = (np.clip(samples(name), -1, 1) * 32767).astype("<i2").tobytes()
    step = int(chunk_s * RATE) * 2
    return [data[start:start + step] for start in range(0, len(data), step)]


class ScriptedSTT:
    """A recogniser that hears the script: the text for the utterance's length, after `delay_s` of 'work'."""

    def __init__(self, script: str, delay_s: float = 0.0):
        self.name = script
        self.heard = SCRIPTS[script][1]
        self.delay_s = delay_s
        self.calls: list[tuple[float, float, str]] = []       # (monotonic, seconds of audio, text)

    async def __call__(self, audio: np.ndarray, language: str | None = None) -> str:
        if self.delay_s:
            await asyncio.sleep(self.delay_s)
        seconds = len(audio) / RATE
        text = ""
        for at, words in self.heard:
            if seconds + 1e-9 >= at:
                text = words
        self.calls.append((time.monotonic(), seconds, text))
        return text


if __name__ == "__main__":
    FOLDER.mkdir(parents=True, exist_ok=True)
    for fixture in LAYOUTS:
        (FOLDER / fixture).write_bytes(synthesise(fixture))
        print(fixture, (FOLDER / fixture).stat().st_size, "bytes")
