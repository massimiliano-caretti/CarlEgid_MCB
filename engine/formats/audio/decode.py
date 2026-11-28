"""
Audio samples for the pictures (waveform, spectrogram): a float32 mono signal of at most max_samples values.

WAV and AIFF / AIFC with PCM or float samples are read directly (memory-mapped; a long file is averaged in blocks
down to max_samples, which lowers the effective sample rate: the result says which). Every other format (MP3, FLAC,
Ogg, M4A, tracker modules when ffmpeg has libopenmpt...) goes through ffmpeg when it is installed: decoded to 32-bit
float mono at a rate chosen so the signal fits max_samples, at most max_seconds long, inside the sandbox prefix the
caller gives (network off, the file readable).
"""

from __future__ import annotations

import subprocess
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from engine.core.platform import processes
from engine.formats.audio import AudioError

DIRECT_MAX_BYTES = 4 * 1024 * 1024 * 1024
BLOCK_FRAMES = 1 << 20
MIN_RATE = 2000


@dataclass
class Signal:
    samples: np.ndarray              # float32 mono, -1..1
    rate: float                      # effective sample rate
    source_rate: int
    duration_s: float                # of the decoded part
    complete: bool                   # False when only the first max_seconds were decoded
    decoder: str                     # "CarlEgid" or "ffmpeg"


def find_ffmpeg(configured: str = "") -> str | None:
    from engine.core.platform.program_paths import find_configured, which

    return find_configured(configured) if configured else which("ffmpeg")


def decode(path: Path, max_samples: int = 8_000_000, max_seconds: float = 3600.0, ffmpeg: str | None = None,
           prefix: list[str] | None = None, timeout_s: float = 300.0, analysis_rate: int = 22050) -> Signal:
    path = Path(path)
    with open(path, "rb") as handle:
        head = handle.read(12)
    if head[:4] in (b"RIFF", b"FORM") and head[8:12] in (b"WAVE", b"AIFF", b"AIFC"):
        try:
            return _direct(path, max_samples, max_seconds)
        except AudioError:
            if not ffmpeg:
                raise
    if not ffmpeg:
        raise AudioError(f"decoding {path.suffix or 'this file'} needs ffmpeg (not found): install ffmpeg, or "
                         "convert the file to WAV")
    return _ffmpeg(path, max_samples, max_seconds, ffmpeg, prefix, timeout_s, analysis_rate)


def _direct(path: Path, max_samples: int, max_seconds: float) -> Signal:
    from engine.formats.audio.binary import FileBytes
    from engine.formats.audio.riff import parse_riff

    size = path.stat().st_size
    with open(path, "rb") as handle:
        riff = parse_riff(FileBytes(handle, size), size)
    encoding = riff.encoding
    if encoding not in ("PCM", "IEEE float", "NONE", "twos", "sowt", "fl32", "FL32", "fl64", "FL64") or \
            riff.bits not in (8, 16, 24, 32, 64) or not riff.channels or not riff.sample_rate:
        raise AudioError(f"{riff.container} with {encoding} {riff.bits}-bit samples: needs ffmpeg")
    if riff.data_size > DIRECT_MAX_BYTES:
        raise AudioError("WAV / AIFF over 4 GB: decoded through ffmpeg")
    width = riff.bits // 8
    frame_bytes = width * riff.channels
    frames = min(riff.data_size // frame_bytes, int(max_seconds * riff.sample_rate))
    if frames <= 0:
        raise AudioError("no samples")
    complete = frames >= riff.data_size // frame_bytes
    raw = np.memmap(path, dtype=np.uint8, mode="r", offset=riff.data_offset, shape=(frames * frame_bytes,))
    factor = max(1, -(-frames // max_samples))
    block = max(1, BLOCK_FRAMES // factor) * factor              # frames converted at a time (bounded memory)
    pieces = []
    for first in range(0, frames - frames % factor if frames >= factor else frames, block):
        count = min(block, frames - first)
        count -= count % factor
        if count <= 0:
            break
        values = _samples(raw[first * frame_bytes:(first + count) * frame_bytes], riff, width)
        mono = values.reshape(-1, riff.channels).mean(axis=1)
        pieces.append(mono.reshape(-1, factor).mean(axis=1) if factor > 1 else mono)
    del raw
    if not pieces:
        raise AudioError("no samples")
    mono = np.concatenate(pieces).astype(np.float32)
    rate = riff.sample_rate / factor
    return Signal(np.ascontiguousarray(mono), rate, int(riff.sample_rate), len(mono) / rate, complete, "CarlEgid")


def _samples(raw, riff, width: int) -> np.ndarray:
    """float32 values of interleaved PCM / float bytes."""
    order = ">" if riff.big_endian else "<"
    if width == 3:
        triples = np.asarray(raw).reshape(-1, 3).astype(np.int32)
        if riff.big_endian:
            values = triples[:, 0] << 16 | triples[:, 1] << 8 | triples[:, 2]
        else:
            values = triples[:, 2] << 16 | triples[:, 1] << 8 | triples[:, 0]
        return np.where(values >= 1 << 23, values - (1 << 24), values).astype(np.float32) / float(1 << 23)
    if riff.float_samples:
        return np.nan_to_num(np.frombuffer(raw, dtype=f"{order}f{width}").astype(np.float32), nan=0.0,
                             posinf=1.0, neginf=-1.0)
    if width == 1:
        if riff.container in ("WAV", "RF64"):
            return (np.frombuffer(raw, dtype=np.uint8).astype(np.float32) - 128.0) / 128.0
        return np.frombuffer(raw, dtype=np.int8).astype(np.float32) / 128.0
    return np.frombuffer(raw, dtype=f"{order}i{width}").astype(np.float32) / float(1 << (8 * width - 1))


def _ffmpeg(path: Path, max_samples: int, max_seconds: float, ffmpeg: str, prefix: list[str] | None,
            timeout_s: float, analysis_rate: int) -> Signal:
    duration = probe_duration(path)
    span = min(duration or max_seconds, max_seconds)
    rate = int(max(MIN_RATE, min(analysis_rate, max_samples / max(span, 1.0))))
    command = [*(prefix or []), ffmpeg, "-nostdin", "-hide_banner", "-v", "error", "-i", str(path), "-t",
               f"{max_seconds:.3f}", "-vn", "-ac", "1", "-ar", str(rate), "-f", "f32le", "-"]
    try:
        run = processes.run(command, capture_output=True, timeout=timeout_s, check=False)
    except subprocess.TimeoutExpired as exc:
        raise AudioError(f"ffmpeg did not finish in {timeout_s:.0f} s") from exc
    except OSError as exc:
        raise AudioError(f"ffmpeg not started: {exc}") from exc
    if run.returncode != 0 or not run.stdout:
        message = run.stderr.decode("utf-8", "replace").strip()[-400:]
        raise AudioError(f"ffmpeg could not decode {path.name}: {message or 'no audio'}")
    samples = np.frombuffer(run.stdout[:len(run.stdout) // 4 * 4], dtype="<f4")[:max_samples].astype(np.float32)
    complete = duration is None or duration <= max_seconds + 0.5
    return Signal(np.clip(samples, -1.0, 1.0), float(rate), 0, len(samples) / rate, complete, "ffmpeg")


def probe_duration(path: Path) -> float | None:
    """The duration from the tags reader (no program run), None when unknown."""
    try:
        from engine.formats.audio.tags import read_audio_info

        return read_audio_info(path).duration_s
    except Exception:                                # any format the readers do not know: ffmpeg decides
        return None
