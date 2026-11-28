"""
The owner's voice samples for the voice studio's "Upload a file" (the `speech` capability): the WAV files of his
voices folder (data/voices/<user>/<name>.wav, the samples his saved voices were made from) and the recordings made
with "Record" in the clone form (data/voices/<user>/recordings/<time>.wav), so the chooser opens on what he recorded.

  listing(data_dir, opened)        [{id, kind, name, created, seconds, size}] newest first, at most MAX_LISTED
  read(data_dir, opened, id)       (wav bytes, file name) of one of them
  save_recording(data_dir, opened, name, type, data)   a recording checked like a clone sample
                                   (speech_audio.check_sample: 5-60 s of sound) and kept as a 24 kHz mono WAV

ids: "voice:<name>" (a saved voice's sample) | "recording:<time>". Every call: the capability declared and the
artifact's OWNER only (as speech.record), always inside the viewer's own folder (never another user's). Nothing is
ever deleted here; a full recordings folder (MAX_RECORDINGS) refuses a new one instead.
"""

from __future__ import annotations

import re
import wave
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from engine.assistant.artifacts.runtime import SPEECH
from engine.assistant.artifacts.runtime import speech_audio as audio_tools
from engine.assistant.artifacts.runtime.access import Opened, RuntimeRefused, require, require_owner
from engine.assistant.artifacts.runtime.ask import AskLimiter
from engine.core.i18n import msg

RECORDINGS = "recordings"
VOICE, RECORDING = "voice", "recording"
MAX_LISTED = 200
MAX_RECORDINGS = 500
RECORD_PER_MINUTE, RECORD_PER_HOUR = 6, 60
RECORD_LIMITER = AskLimiter(RECORD_PER_MINUTE, RECORD_PER_HOUR)
_STEM = re.compile(r"^[A-Za-z0-9_-]{1,80}$")       # a voice name (voice_name) or a recording's time; never a cache file


def check(opened: Opened) -> None:
    """RuntimeRefused unless the capability is declared and the viewer is the artifact's owner, signed in."""
    require(opened, SPEECH)
    require_owner(opened)
    if not opened.viewer.user_id:
        raise RuntimeRefused(403, msg("Only the owner of the artifact can decide this"))


def _folder(data_dir: Path, opened: Opened) -> Path:
    """Where the owner's new recordings go (his account's voices folder, voice_store.py)."""
    from engine.assistant.speech.cloned_voice import saved_voices_folder

    check(opened)
    return saved_voices_folder(Path(data_dir), opened.viewer.user_id)


def _folders(data_dir: Path, opened: Opened) -> list[Path]:
    """Every folder of the owner's voices (his account's, a person's, the place of before)."""
    from engine.assistant.speech import voice_store

    check(opened)
    return voice_store.folders(Path(data_dir), opened.viewer.user_id)


def _seconds(path: Path) -> float | None:
    try:
        with wave.open(str(path), "rb") as clip:
            rate = clip.getframerate()
            return round(clip.getnframes() / rate, 2) if rate else None
    except (wave.Error, EOFError, OSError):
        return None


def _row(path: Path, kind: str) -> dict[str, Any]:
    stat = path.stat()
    name = path.stem.replace("_", " ").title() if kind == VOICE else path.stem   # a recording: its time
    return {"id": f"{kind}:{path.stem}", "kind": kind, "name": name,
            "created": datetime.fromtimestamp(stat.st_mtime, timezone.utc).isoformat(timespec="seconds"),
            "seconds": _seconds(path), "size": stat.st_size, "_mtime": stat.st_mtime}


def _files(folder: Path) -> list[tuple[Path, str]]:
    found = [(path, VOICE) for path in folder.glob("*.wav") if _STEM.match(path.stem)] if folder.is_dir() else []
    recordings = folder / RECORDINGS
    if recordings.is_dir():
        found += [(path, RECORDING) for path in recordings.glob("*.wav") if _STEM.match(path.stem)]
    return [(path, kind) for path, kind in found if path.is_file() and not path.is_symlink()]


def listing(data_dir: Path, opened: Opened) -> dict[str, Any]:
    """The owner's samples and recordings, newest first: {samples: [...], total}."""
    seen: set[tuple[str, str]] = set()
    rows = []
    for folder in _folders(data_dir, opened):
        for path, kind in _files(folder):
            if (kind, path.stem) not in seen:               # the first folder holding a name wins (voice_store)
                seen.add((kind, path.stem))
                rows.append(_row(path, kind))
    rows.sort(key=lambda row: row.pop("_mtime"), reverse=True)
    return {"samples": rows[:MAX_LISTED], "total": len(rows)}


def read(data_dir: Path, opened: Opened, sample_id: str) -> tuple[bytes, str]:
    """(the WAV bytes, its file name) of one sample of the owner; 404 for anything else."""
    kind, _, stem = str(sample_id or "").partition(":")
    if kind not in (VOICE, RECORDING) or not _STEM.match(stem):
        raise RuntimeRefused(404, msg("Unknown audio file"))
    holding = [folder for folder in _folders(data_dir, opened)
               if ((folder / RECORDINGS if kind == RECORDING else folder) / f"{stem}.wav").is_file()]
    folder = holding[0] if holding else _folder(data_dir, opened)
    path = (folder / RECORDINGS if kind == RECORDING else folder) / f"{stem}.wav"
    if not path.is_file() or path.is_symlink() or not path.resolve().is_relative_to(folder.resolve()):
        raise RuntimeRefused(404, msg("Unknown audio file"))
    if path.stat().st_size > audio_tools.MAX_SAMPLE_BYTES:
        raise RuntimeRefused(413, msg("File too large"))
    return path.read_bytes(), path.name


def save_recording(data_dir: Path, opened: Opened, name: Any, content_type: Any, data: bytes,
                   limiter: AskLimiter | None = None) -> dict[str, Any]:
    """A recording of the clone form kept in recordings/ (checked like a sample): its listing row."""
    folder = _folder(data_dir, opened) / RECORDINGS
    if not (limiter or RECORD_LIMITER).take(opened.artifact_id, opened.viewer.key):
        raise RuntimeRefused(429, msg("Too many recordings in a short time: try again later"))
    if folder.is_dir() and sum(1 for _ in folder.glob("*.wav")) >= MAX_RECORDINGS:
        raise RuntimeRefused(409, msg("The recordings folder is full ({count} files)", count=MAX_RECORDINGS))
    wav, _seconds_full = audio_tools.check_sample(name, content_type, data)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{datetime.now().strftime('%Y%m%d-%H%M%S-%f')}.wav"
    path.write_bytes(wav)
    row = _row(path, RECORDING)
    row.pop("_mtime")
    return row
