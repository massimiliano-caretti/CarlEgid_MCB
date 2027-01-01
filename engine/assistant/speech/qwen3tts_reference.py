"""
The reference Qwen3-TTS speaks a saved voice from: a short clip of the voice and what is said in it.

Qwen3-TTS clones best when it continues a reference whose words it knows (its "ICL" mode, the one its report measures)
and a long reference only slows every sentence down (its codes are part of each prompt). So a saved voice (up to
SAVED_SECONDS of audio) gets, next to it:

  <name>.qwen3tts.wav   at most CLIP_MAX_S of it, after its leading silence, cut at the quietest moment between
                        CLIP_MIN_S and CLIP_MAX_S (never in the middle of a word when there is a pause)
  <name>.qwen3tts.txt   the clip's transcript, by CarlEgid's own speech recognition (faster-whisper, local); written
                        only when the transcription gave words, so a later try can still give them

Both are made once (again only when the voice is newer) and go to the trash with the voice
(clone_engines.caches). Without a transcript the helper uses the clip's speaker embedding only (x-vector mode).

  prepare(reference, transcribe)  (clip path, transcript or "") - blocking: call it in a thread
  cut_point(samples, rate)        the sample index the clip ends at
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Callable

import numpy as np

from engine.assistant.speech import clone_engines

logger = logging.getLogger(__name__)

CLIP_MIN_S, CLIP_MAX_S = 6.0, 12.0
FRAME_S = 0.03                         # the loudness window the pause is looked for with
SILENCE = 0.02                         # peak below which the start of a sample is silence

Transcribe = Callable[[bytes], str]


def _fresh(path: Path, than: Path) -> bool:
    return path.is_file() and path.stat().st_mtime_ns >= than.stat().st_mtime_ns


def lead_in(samples: np.ndarray, rate: int) -> int:
    """The first sample of the voice (leading silence skipped, a few milliseconds kept)."""
    loud = np.flatnonzero(np.abs(samples) >= SILENCE)
    return max(0, int(loud[0]) - int(0.05 * rate)) if len(loud) else 0


def cut_point(samples: np.ndarray, rate: int) -> int:
    """Where the clip ends: all of a short sample, else the quietest FRAME_S window between CLIP_MIN_S and CLIP_MAX_S."""
    if len(samples) <= int(CLIP_MAX_S * rate):
        return len(samples)
    frame = max(1, int(FRAME_S * rate))
    start, stop = int(CLIP_MIN_S * rate) // frame, int(CLIP_MAX_S * rate) // frame
    usable = samples[: stop * frame].reshape(-1, frame)
    energy = np.sqrt(np.mean(usable[start:stop] ** 2, axis=1))
    return (start + int(np.argmin(energy))) * frame + frame // 2


def make_clip(reference: Path, clip: Path) -> bytes:
    """Writes the clip of the saved voice and returns its WAV bytes."""
    from engine.assistant.artifacts.runtime.speech_audio import _samples, encode

    samples, rate = _samples(Path(reference).read_bytes())
    samples = samples[lead_in(samples, rate):]
    wav = encode(samples[: cut_point(samples, rate)], rate)
    clip.write_bytes(wav)
    return wav


def prepare(reference: Path, transcribe: Transcribe | None = None) -> tuple[Path, str]:
    """(the clip, its transcript or ""): from the caches when they are newer than the voice, else made now. A clip that
    cannot be made leaves the whole voice as the reference, without a transcript."""
    reference = Path(reference)
    stem = reference.stem
    clip = reference.with_name(stem + clone_engines.QWEN3TTS_CLIP_SUFFIX)
    text_file = reference.with_name(stem + clone_engines.QWEN3TTS_TEXT_SUFFIX)
    try:
        wav = clip.read_bytes() if _fresh(clip, reference) else make_clip(reference, clip)
    except (OSError, ValueError, EOFError) as exc:
        logger.info("Qwen3-TTS clip of %s not made: %s", stem, exc)
        return reference, ""
    if _fresh(text_file, clip):
        return clip, text_file.read_text(encoding="utf-8").strip()
    if transcribe is None:
        return clip, ""
    try:
        text = " ".join(str(transcribe(wav) or "").split())
    except Exception as exc:                    # no speech model here, or it failed: the embedding alone is used
        logger.info("Qwen3-TTS clip of %s not transcribed: %s", stem, exc)
        return clip, ""
    if text:
        text_file.write_text(text, encoding="utf-8")
    return clip, text
