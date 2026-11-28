"""
How fast the synthetic person speaks, chosen by the listener (the owner, 2026-11-17: "vorrei poter variare la
velocità con cui parla la persona sintetica").

One multiplier per user (1 = her natural pace), kept in data/voice_tempo.json and set from the slider of her window
(interface/js/components/companion_tempo.js, GET / POST /api/speech/tempo). It applies on top of everything else
(the persona's speed, the chat's "speak slower" override, her feeling's rate) to every reading of /synthesize:
  Piper / Kokoro   their own speed (Piper's length scale, Kokoro's speed): the words are spoken faster, not shifted
  saved (cloned)   the clone has no pace of its own: the finished clip is time-stretched with FFmpeg's atempo
                   (WSOLA: the pitch stays her own); without FFmpeg the clip plays at its own pace
Her lips follow: their levels and visemes are taken from the clip as played. A preview with explicit values (the
persona editor) is never changed. 1 = no file read beyond the cached value, every clip byte-identical.
"""

from __future__ import annotations

import json
import logging
import tempfile
import threading
from pathlib import Path

logger = logging.getLogger(__name__)

MIN_TEMPO, MAX_TEMPO, TEMPO_STEP = 0.5, 2.0, 0.05     # atempo's single-filter range; the slider's step
FILE_NAME = "voice_tempo.json"
STRETCH_TIMEOUT_S = 30.0
_lock = threading.Lock()


def clamp(value) -> float:
    """A tempo in range, on the slider's steps (1.0 for anything unreadable)."""
    try:
        tempo = float(value)
    except (TypeError, ValueError):
        return 1.0
    if tempo != tempo:                                       # NaN
        return 1.0
    tempo = min(MAX_TEMPO, max(MIN_TEMPO, tempo))
    return round(round(tempo / TEMPO_STEP) * TEMPO_STEP, 2)


def _key(user_id: str | None) -> str:
    return user_id or "owner"


def _read(data_dir: Path) -> dict[str, float]:
    try:
        raw = json.loads((Path(data_dir) / FILE_NAME).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {str(key): clamp(value) for key, value in raw.items()} if isinstance(raw, dict) else {}


def get(data_dir: Path, user_id: str | None) -> float:
    """The user's tempo (1.0 without a choice)."""
    return _read(data_dir).get(_key(user_id), 1.0)


def for_settings(settings, user_id: str | None) -> float:
    """The user's tempo from the engine's settings (1.0 when they have no data folder)."""
    data_dir = getattr(getattr(settings, "paths", None), "data_dir", None)
    return get(data_dir, user_id) if data_dir else 1.0


def set_tempo(data_dir: Path, user_id: str | None, value) -> float:
    """Remembers the user's tempo (1.0 removes the choice); the stored value."""
    tempo = clamp(value)
    with _lock:
        tempos = _read(data_dir)
        if abs(tempo - 1.0) < 0.005:
            tempos.pop(_key(user_id), None)
        else:
            tempos[_key(user_id)] = tempo
        path = Path(data_dir) / FILE_NAME
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps(tempos, indent=1, sort_keys=True), encoding="utf-8")
        temporary.replace(path)
    return tempo


def stretch(wav: bytes, tempo: float) -> bytes:
    """The clip `tempo` times faster with its pitch kept (FFmpeg atempo); unchanged at 1 or without FFmpeg."""
    if abs(tempo - 1.0) < 0.005 or not wav:
        return wav
    from engine.core.platform import os_support

    program = os_support.find_program("ffmpeg")
    if not program:
        logger.info("Voice tempo not applied to a saved voice: FFmpeg not found")
        return wav
    from engine.formats.common.programs import ConversionFailed, run_program
    from engine.formats.common.safety import UnsafeDocument

    with tempfile.TemporaryDirectory(prefix="carlegid_tempo_") as folder:
        work = Path(folder)
        (work / "input.wav").write_bytes(wav)
        try:
            run_program([program, "-nostdin", "-y", "-loglevel", "error", "-i", "input.wav",
                         "-filter:a", f"atempo={clamp(tempo):.2f}", "output.wav"], work, timeout_s=STRETCH_TIMEOUT_S)
        except (ConversionFailed, UnsafeDocument, OSError) as exc:
            logger.info("Voice tempo not applied: %s", exc)
            return wav
        output = work / "output.wav"
        return output.read_bytes() if output.is_file() and output.stat().st_size else wav


__all__ = ["MAX_TEMPO", "MIN_TEMPO", "TEMPO_STEP", "clamp", "for_settings", "get", "set_tempo", "stretch"]
