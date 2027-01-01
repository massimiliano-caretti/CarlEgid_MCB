"""
DESK-10: the streaming recogniser of the desktop voice. Audio comes in (the browser's microphone, 16 kHz 16-bit mono,
or a file decoded by speech_to_text.decode_audio); the endpointer (voice_endpoint.py) finds the utterance; the
transcriber (CarlEgid's local speech-to-text, speech_to_text.SpeechToText on the engine's own device setting; the tests:
a scripted fake) is run on the audio so far:

  partials   every partial_ms of new speech, one transcription at a time (a slow one is never queued behind
             itself: the next starts from the audio as it is then); each partial goes to on_partial. A transcriber
             slower than the partials' pace (its last run took longer than partial_ms: faster-whisper on a busy CPU,
             whose cost hardly depends on the audio's length) gets no partials: each one would only delay the final
  the tail   at the first pause after speech (voice_endpoint.PAUSE_MS of silence) the transcription of the whole
             utterance starts (right after a partial still running, never blocking the audio); when the endpoint
             follows with no voice in between, that text IS the final: the end of the utterance waits for no new
             transcription (measured: final_wait_ms)
  final      at the endpoint (endpoint_ms of silence, the push-to-talk release, the file's end, MAX_MS): the text
             goes to on_final with the utterance's timings

Push-to-talk: the utterance runs from the press to the release; the energy only finds the pauses. Continuous: the
endpointer starts and ends each utterance (desktop_agent.voice_continuous). A file: its audio fed at once, partials
at the same audio offsets as live. Nothing here acts on the desktop: it only hands text over (voice_control.py).
"""

from __future__ import annotations

import asyncio
import inspect
import logging
import time
from dataclasses import dataclass, field
from typing import Awaitable, Callable

import numpy as np

from engine.tools.desktop.voice_endpoint import END, FRAME, ONSET, PAUSE, RATE, RESUME, Endpointer

logger = logging.getLogger(__name__)

PTT, CONTINUOUS, FILE = "ptt", "continuous", "file"
TAIL_PAD_S = 0.2                         # audio kept after the last voiced frame for the final transcription
PREROLL_S = 0.3                          # audio kept before the onset: a soft first consonant ("sc" of "scorri")
                                         # is under the energy threshold (measured live: "scorri" heard "e ancora")
Transcribe = Callable[[np.ndarray, "str | None"], str]


@dataclass
class Timing:
    """One utterance's clocks (monotonic seconds) and counts."""

    started: float = 0.0                 # the onset (or the push-to-talk press)
    ended: float = 0.0                   # the endpoint was decided (silence, release, file end)
    final_at: float = 0.0                # the final text was ready
    voice_s: float = 0.0                 # seconds of audio in the utterance
    partials: int = 0
    stt_ms: list = field(default_factory=list)
    tail_used: bool = False              # the final is the transcription started at the pause
    partials_skipped: int = 0            # partials not run: the transcriber is slower than their pace

    def final_wait_ms(self) -> float:
        return round((self.final_at - self.ended) * 1000, 3) if self.ended and self.final_at else 0.0

    def as_dict(self) -> dict:
        return {"voice_s": round(self.voice_s, 3), "partials": self.partials, "tail_used": self.tail_used,
                "final_wait_ms": self.final_wait_ms(), "partials_skipped": self.partials_skipped, "stt_ms": [round(value, 1) for value in self.stt_ms]}


class Recogniser:
    def __init__(self, transcribe: Transcribe, *, mode: str = PTT, language: str | None = None,
                 partial_ms: float = 400, endpoint_ms: float = 600,
                 on_onset: Callable[[str], Awaitable[None]] | None = None,
                 on_partial: Callable[[str], Awaitable[None]] | None = None,
                 on_final: Callable[[str, Timing], Awaitable[None]] | None = None,
                 offline: bool = False, clock: Callable[[], float] = time.monotonic):
        self.transcribe, self.mode, self.language = transcribe, mode, language
        self.partial_s = max(0.1, partial_ms / 1000)
        self.endpointer = Endpointer(endpoint_ms=endpoint_ms)
        self.on_onset, self.on_partial, self.on_final = on_onset, on_partial, on_final
        self.offline, self.clock = offline, clock
        self._async = inspect.iscoroutinefunction(transcribe) or \
            inspect.iscoroutinefunction(getattr(transcribe, "__call__", None))
        self._audio: list[np.ndarray] = []       # the current utterance's samples
        self._samples = 0
        self._ring: list[np.ndarray] = []        # the stream's last second (an onset keeps its first syllable)
        self.active = False                      # an utterance is being heard
        self.timing = Timing()
        self._busy: asyncio.Task | None = None   # the transcription running now (partial or tail)
        self._last_partial_at = 0                # samples of the utterance when the last partial started
        self._tail: asyncio.Task | None = None
        self._tail_samples = 0
        self._last_text = ""
        self._pace = getattr(transcribe, "pace", None)     # the speech-to-text's own last run, across utterances
        self._last_run_s = float((self._pace or {}).get("s", 0.0))   # partials are paced by it
        self.closed = False

    # ---- the utterance
    def _begin(self, keep_from: int = 0) -> None:
        self.active = True
        self.timing = Timing(started=self.clock())
        self._last_partial_at, self._tail, self._tail_samples, self._last_text = 0, None, 0, ""
        if keep_from:                            # the onset's own frames belong to the utterance
            kept = self._recent(keep_from)
            self._audio, self._samples = [kept], len(kept)
        else:
            self._audio, self._samples = [], 0

    def _recent(self, samples: int) -> np.ndarray:
        joined = np.concatenate(self._ring) if self._ring else np.zeros(0, dtype=np.float32)
        return joined[-samples:] if samples else joined[:0]

    def _remember(self, chunk: np.ndarray) -> None:
        self._ring.append(chunk)
        while sum(len(part) for part in self._ring) > RATE and len(self._ring) > 1:
            self._ring.pop(0)

    def utterance(self, until: int | None = None) -> np.ndarray:
        data = np.concatenate(self._audio) if self._audio else np.zeros(0, dtype=np.float32)
        return data if until is None else data[:until]

    async def press(self) -> None:
        """Push-to-talk pressed: the utterance starts now (the onset, without waiting for the voice)."""
        if self.active or self.closed:
            return
        self._begin()
        if self.on_onset is not None:
            await self.on_onset(PTT)

    async def release(self) -> None:
        """Push-to-talk released, or the file ended: the endpoint now."""
        if not self.active:
            return
        self.endpointer.force_end()
        await self._final()

    async def feed(self, samples: np.ndarray) -> None:
        if self.closed:
            return
        chunk = np.asarray(samples, dtype=np.float32).ravel()
        self._remember(chunk)
        if self.active:
            self._audio.append(chunk)
            self._samples += len(chunk)
        for event in self.endpointer.feed(chunk):
            await self._event(event)
        if self.active:
            await self._maybe_partial()

    async def _event(self, event) -> None:
        if event.kind == ONSET:
            if self.active:
                self._tail = None                    # push-to-talk: speech again after a long pause
                return
            if self.mode == PTT:
                return                               # push-to-talk listens only between press and release
            back = int((event.at - event.voice_start + PREROLL_S) * RATE)
            self._begin(keep_from=back)
            if self.on_onset is not None:
                await self.on_onset(CONTINUOUS if self.mode == CONTINUOUS else FILE)
        elif not self.active:
            return
        elif event.kind == RESUME:
            self._tail = None                        # the early final no longer covers the utterance
        elif event.kind == PAUSE:
            await self._start_tail()
        elif event.kind == END and self.mode != PTT:
            await self._final()

    # ---- transcriptions
    async def _run(self, audio: np.ndarray) -> str:
        began = time.monotonic()
        try:
            if self._async:                                      # the tests' scripted recogniser
                text = await self.transcribe(audio, self.language)
            else:
                text = await asyncio.to_thread(self.transcribe, audio, self.language)
        except Exception as exc:                     # a failed partial is skipped; a failed final is ""
            logger.warning("Desktop voice: a transcription failed: %s", exc)
            text = ""
        self._last_run_s = time.monotonic() - began
        if self._pace is not None:
            self._pace["s"] = self._last_run_s
        self.timing.stt_ms.append(self._last_run_s * 1000)
        return " ".join(str(text or "").split())

    async def _maybe_partial(self) -> None:
        if self._busy is not None and not self._busy.done():
            return
        if self._samples - self._last_partial_at < self.partial_s * RATE or self.on_partial is None:
            return
        self._last_partial_at = self._samples
        if self._last_run_s > self.partial_s and not self.offline:
            self.timing.partials_skipped += 1        # too slow for partials: the STT stays free for the final
            return
        audio = self.utterance()

        async def partial() -> None:
            text = await self._run(audio)
            if text and text != self._last_text and self.active:
                self._last_text = text
                self.timing.partials += 1
                await self.on_partial(text)
        self._busy = asyncio.ensure_future(partial())
        if self.offline:
            await self._busy

    async def _start_tail(self) -> None:
        silent = self.endpointer._silence * FRAME
        end = min(self._samples, self._samples - silent + int(TAIL_PAD_S * RATE))
        self._tail_samples = self._samples
        self._tail = asyncio.ensure_future(self._after(self._busy, self.utterance(max(end, 1))))
        self._busy = self._tail
        if self.offline:
            await self._tail

    async def _after(self, running: asyncio.Task | None, audio: np.ndarray) -> str:
        """The tail, after the transcription still running (one at a time), without holding the audio up."""
        if running is not None and not running.done():
            await asyncio.wait({running})
        return await self._run(audio)

    async def _final(self) -> None:
        self.active = False
        timing = self.timing
        timing.ended = self.clock()
        timing.voice_s = self._samples / RATE
        tail = self._tail
        if tail is not None:
            text = await tail
            timing.tail_used = True
        else:
            if self._busy is not None and not self._busy.done():
                try:
                    await self._busy
                except Exception:                    # a partial's failure never loses the final
                    pass
            text = await self._run(self.utterance()) if self._samples else ""
        timing.final_at = self.clock()
        self._audio, self._samples, self._tail = [], 0, None
        if self.on_final is not None:
            await self.on_final(text, timing)

    def close(self) -> None:
        self.closed = True
        self.active = False
        for task in (self._busy, self._tail):
            if task is not None and not task.done():
                task.cancel()


async def recognise_file(samples: np.ndarray, recogniser: Recogniser, chunk_s: float = 0.02) -> None:
    """A whole file through the live path, at its audio offsets (partials where they would come live)."""
    step = max(1, int(chunk_s * RATE))
    for start in range(0, len(samples), step):
        await recognise_chunk(recogniser, samples[start:start + step])
    if recogniser.active:
        await recogniser.release()


async def recognise_chunk(recogniser: Recogniser, chunk: np.ndarray) -> None:
    await recogniser.feed(chunk)


def stt_transcriber(stt) -> Transcribe:
    """CarlEgid's local speech-to-text (engine/assistant/speech/speech_to_text.py, its fast model and its own device
    setting) on float samples."""
    from engine.tools.desktop.voice_endpoint import wav_bytes

    pace = _PACES.setdefault(id(stt), {"s": 0.0})          # one engine STT: its speed outlives a socket

    def run(samples: np.ndarray, language: str | None) -> str:
        began = time.monotonic()
        try:
            return stt.transcribe(wav_bytes(samples), language)
        finally:
            pace["s"] = time.monotonic() - began
    run.pace = pace                                          # type: ignore[attr-defined]
    return run


_PACES: dict[int, dict] = {}


__all__ = ["CONTINUOUS", "FILE", "PTT", "Recogniser", "Timing", "recognise_file", "stt_transcriber"]
