"""
The last voice clips, kept a short while so the avatar's mouth can be built from them (owner 2026-11-16: the lips
synced better): the synthesis route remembers each clip it returns (with its text, language and, from
Kokoro, its phonemes' durations), the companion window names the clip it plays by the SHA-1 of its bytes, and the
mouth's track (track.build) is made once per clip, in a worker thread, as soon as the clip is remembered.

  audio_id(wav)                    the clip's name: the hex SHA-1 of its bytes (the browser computes the same)
  note_timings(wav, timings)       a voice told when it said each phoneme (Kokoro: phonemes + durations in seconds)
  remember(wav, text, language, align)   keep the clip (KEEP of them) and start building its track; returns audio_id
                                   (align False: only a clip with its voice's own timings, the others are skipped)
  track_for(audio_id, wait_s)      the clip's Track, waiting for its build up to wait_s; None when unknown
"""

from __future__ import annotations

import hashlib
import logging
import threading
from collections import OrderedDict
from concurrent.futures import Future, ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout

from engine.integrations.lipsync import features, track

logger = logging.getLogger(__name__)

KEEP = 24                           # clips kept (a long answer is read sentence by sentence)
_lock = threading.Lock()
_tracks: OrderedDict[str, Future] = OrderedDict()
_timings: OrderedDict[str, dict] = OrderedDict()
_pool: ThreadPoolExecutor | None = None


def audio_id(wav: bytes) -> str:
    return hashlib.sha1(wav).hexdigest()


def _executor() -> ThreadPoolExecutor:
    global _pool
    if _pool is None:
        _pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="lipsync")
    return _pool


def _bounded(store: OrderedDict) -> None:
    while len(store) > KEEP:
        store.popitem(last=False)


def note_timings(wav: bytes, timings: dict) -> None:
    with _lock:
        _timings[audio_id(wav)] = timings
        _bounded(_timings)


def _build(wav: bytes, text: str | None, language: str | None, timings: dict | None) -> track.Track:
    samples, rate = features.read_wav(wav)
    built = track.build(samples, rate, text, language, timings)
    logger.debug("Lip-sync track: %s, %.1f s of voice in %.1f ms", built.source, len(samples) / rate, built.ms)
    return built


def remember(wav: bytes, text: str | None, language: str | None, align: bool = True) -> str | None:
    """Keep the clip and build its track; with `align` False only a clip whose voice told its timings (else None)."""
    name = audio_id(wav)
    with _lock:
        if name in _tracks:
            _tracks.move_to_end(name)
            return name
        timings = _timings.get(name)
        if timings is None and not align:
            return None
        _tracks[name] = _executor().submit(_build, wav, text if align else None, language, timings)
        _bounded(_tracks)
    return name


def track_for(name: str | None, wait_s: float = 0.5) -> track.Track | None:
    if not name:
        return None
    with _lock:
        future = _tracks.get(name)
    if future is None:
        return None
    try:
        return future.result(timeout=max(0.0, wait_s))
    except FutureTimeout:
        return None
    except Exception as exc:                                  # a clip that cannot be read: the loudness alone
        logger.info("Lip-sync track not built: %s", exc)
        return None


def clear() -> None:
    with _lock:
        _tracks.clear()
        _timings.clear()


__all__ = ["KEEP", "audio_id", "clear", "note_timings", "remember", "track_for"]
