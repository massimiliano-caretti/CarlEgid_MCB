"""
DESK-10: where an utterance starts and ends in a stream of microphone audio (16 kHz mono), measured on its energy
alone: no model, no GPU, a few microseconds per 20 ms frame. Pure (numpy only). Imported by the desktop voice path
only (voice_stream.py).

  onset   ONSET_MS of voiced frames (one quieter frame inside them tolerated): the owner is talking. It is the
          barge-in signal (voice_control.py: CarlEgid's voice stops, the desktop's actions pause)
  pause   PAUSE_MS of silence after speech: the recogniser starts the transcription of what was said so far, so the
          final text is usually ready when the endpoint comes (voice_stream.py)
  resume  speech again after a pause: that early transcription no longer covers the utterance
  end     endpoint_ms of silence after speech (desktop_agent.voice_endpoint_ms), or the utterance's MAX_MS: the
          utterance is complete; push-to-talk ends it at the release instead (force_end)

The threshold follows the room: a slow average of the frames that are not speech (background noise plus what is left
of CarlEgid's voice after the browser's echo cancellation), times RATIO, never under MIN_RMS. The first WARMUP_MS
only learn it.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

RATE = 16000
FRAME = 320                            # 20 ms
FRAME_S = FRAME / RATE
ONSET_MS, PAUSE_MS, ENDPOINT_MS, MAX_MS = 120, 200, 600, 30000
MIN_RMS, RATIO, BACKGROUND_WEIGHT, WARMUP_MS = 0.012, 3.0, 0.05, 100
ONSET, PAUSE, RESUME, END = "onset", "pause", "resume", "end"


@dataclass(frozen=True)
class Event:
    kind: str                          # onset | pause | resume | end
    at: float                          # audio time (s from the stream's start) when it was decided
    voice_start: float = 0.0           # onset: when the voiced run began
    voice_end: float = 0.0             # pause / end: the end of the last voiced frame


class Endpointer:
    def __init__(self, endpoint_ms: float = ENDPOINT_MS, onset_ms: float = ONSET_MS, pause_ms: float = PAUSE_MS,
                 max_ms: float = MAX_MS, min_rms: float = MIN_RMS, ratio: float = RATIO):
        self.endpoint_frames = max(1, round(endpoint_ms / 1000 / FRAME_S))
        self.onset_frames = max(1, round(onset_ms / 1000 / FRAME_S))
        self.pause_frames = max(1, round(pause_ms / 1000 / FRAME_S))
        self.max_frames = max(1, round(max_ms / 1000 / FRAME_S))
        self.min_rms, self.ratio = min_rms, ratio
        self._left = np.zeros(0, dtype=np.float32)
        self.frames = 0                # frames seen since the stream began
        self.background: float | None = None
        self.reset()

    def reset(self) -> None:
        """Ready for the next utterance (the room's level is kept)."""
        self.talking = False           # an onset was declared and no end yet
        self._run = 0                  # voiced frames in the current run (before the onset)
        self._run_start = 0
        self._gap = 0
        self._silence = 0              # silent frames since the last voiced one (after the onset)
        self._paused = False
        self.voice_end = 0.0
        self.started_frame = 0

    @property
    def threshold(self) -> float:
        return max(self.min_rms, (self.background or 0.0) * self.ratio)

    def _learn(self, level: float) -> None:
        self.background = level if self.background is None else \
            self.background + (level - self.background) * BACKGROUND_WEIGHT

    def feed(self, samples: np.ndarray) -> list[Event]:
        """Float samples in [-1, 1] (any length): the events decided on the complete 20 ms frames among them."""
        data = np.concatenate([self._left, np.asarray(samples, dtype=np.float32).ravel()])
        whole = len(data) // FRAME * FRAME
        self._left = data[whole:]
        events: list[Event] = []
        for start in range(0, whole, FRAME):
            frame = data[start:start + FRAME]
            level = float(np.sqrt(np.mean(frame * frame)))
            event = self._frame(level)
            if event is not None:
                events.append(event)
        return events

    def _frame(self, level: float) -> Event | None:
        index = self.frames
        self.frames += 1
        now = self.frames * FRAME_S
        warming = index * FRAME_S * 1000 < WARMUP_MS
        voiced = not warming and level > self.threshold
        if not voiced:
            self._learn(level)
        if not self.talking:
            if voiced:
                if self._run == 0:
                    self._run_start = index
                self._run += 1
                self._gap = 0
                if self._run >= self.onset_frames:
                    self.talking, self.started_frame = True, self._run_start
                    self.voice_end = now
                    return Event(ONSET, now, voice_start=self._run_start * FRAME_S)
            elif self._run and self._gap < 1:
                self._gap += 1
            else:
                self._run, self._gap = 0, 0
            return None
        if voiced:
            self.voice_end = now
            self._silence = 0
            if self._paused:
                self._paused = False
                return Event(RESUME, now)
        else:
            self._silence += 1
        if index - self.started_frame >= self.max_frames or self._silence >= self.endpoint_frames:
            self.talking = False
            event = Event(END, now, voice_end=self.voice_end)
            self.reset()
            return event
        if not voiced and not self._paused and self._silence >= self.pause_frames:
            self._paused = True
            return Event(PAUSE, now, voice_end=self.voice_end)
        return None

    def force_end(self) -> Event:
        """Push-to-talk released: the utterance ends now, whatever the energy says."""
        now = self.frames * FRAME_S
        event = Event(END, now, voice_end=self.voice_end or now)
        self.reset()
        return event


def pcm16_to_float(data: bytes) -> np.ndarray:
    """16-bit little-endian PCM (what the browser sends) as float samples in [-1, 1]."""
    usable = len(data) // 2 * 2
    return np.frombuffer(data[:usable], dtype="<i2").astype(np.float32) / 32768.0


def wav_bytes(samples: np.ndarray, rate: int = RATE) -> bytes:
    """Float samples as a 16-bit mono WAV (what speech_to_text.SpeechToText.transcribe reads)."""
    import io
    import wave

    clipped = np.clip(np.asarray(samples, dtype=np.float32), -1.0, 1.0)
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(rate)
        out.writeframes((clipped * 32767).astype("<i2").tobytes())
    return buffer.getvalue()


__all__ = ["END", "Endpointer", "Event", "FRAME", "ONSET", "PAUSE", "RATE", "RESUME", "pcm16_to_float", "wav_bytes"]
