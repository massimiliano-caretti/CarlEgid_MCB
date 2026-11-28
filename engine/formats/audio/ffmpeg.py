"""
Conversions through ffmpeg (used when installed: CarlEgid never installs it; engine/core/program_paths.which finds
it on the PATH, in tools.extra_program_dirs or the carlegid_tools conda environment).

convert(): one input (any file ffmpeg decodes: audio, the audio track of a video, a tracker module when ffmpeg has
libopenmpt) to mp3 / ogg / opus / flac / wav / aiff / m4a (AAC) / alac, with optional bit rate, sample rate,
channels, bit depth, a start / end cut and single-pass EBU R128 loudness normalisation (loudnorm). The tags are
copied (-map_metadata 0); the cover too for the formats that hold one as a picture stream (mp3, flac, m4a, alac).
split_cue(): the tracks of a cue sheet cut out of its audio file, each with its title / artist / album / number.

Every command runs inside the sandbox prefix the caller gives (network off, the input readable, the output folder
writable), with a time limit; the output is always a NEW file (the caller picks a free name).
"""

from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from engine.core.platform import processes
from engine.formats.audio import AudioError


@dataclass(frozen=True)
class Target:
    suffix: str
    encoders: tuple[str, ...]        # the first one ffmpeg has is used
    lossless: bool
    default_kbps: int | None
    cover: bool                      # the format keeps an attached picture stream


TARGETS = {
    "mp3": Target(".mp3", ("libmp3lame", "libshine"), False, 192, True),
    "ogg": Target(".ogg", ("libvorbis",), False, None, False),
    "opus": Target(".opus", ("libopus",), False, 128, False),
    "flac": Target(".flac", ("flac",), True, None, True),
    "wav": Target(".wav", ("pcm_s16le",), True, None, False),
    "aiff": Target(".aiff", ("pcm_s16be",), True, None, False),
    "m4a": Target(".m4a", ("aac", "libfdk_aac"), False, 192, True),
    "alac": Target(".m4a", ("alac",), True, None, True),
}
FORMAT_ALIASES = {"aif": "aiff", "aac": "m4a", "mp4": "m4a", "oga": "ogg", "vorbis": "ogg", "wave": "wav"}
PCM_DEPTHS = {"wav": {16: "pcm_s16le", 24: "pcm_s24le", 32: "pcm_s32le"},
              "aiff": {16: "pcm_s16be", 24: "pcm_s24be", 32: "pcm_s32be"}}
LOUDNORM = "loudnorm=I=-16:TP=-1.5:LRA=11"


def normal_format(name: str) -> str:
    text = str(name or "").strip().lower().lstrip(".")
    text = FORMAT_ALIASES.get(text, text)
    if text not in TARGETS:
        raise AudioError(f"unknown audio format {name!r}: {', '.join(TARGETS)}")
    return text


def parse_time(value) -> float | None:
    """Seconds from 83.5, "83.5", "1:23.5" or "01:01:23"; None when empty."""
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        seconds = float(value)
    else:
        text = str(value).strip()
        if not re.fullmatch(r"\d+(\.\d+)?|(\d+:){1,2}\d+(\.\d+)?", text):
            raise AudioError(f"not a time: {value!r} (seconds, or mm:ss / hh:mm:ss)")
        seconds = 0.0
        for part in text.split(":"):
            seconds = seconds * 60 + float(part)
    if seconds < 0:
        raise AudioError("times cannot be negative")
    return seconds


@lru_cache(maxsize=8)
def encoders_of(ffmpeg: str) -> frozenset[str]:
    try:
        run = subprocess.run([ffmpeg, "-hide_banner", "-encoders"], capture_output=True, timeout=30, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return frozenset()
    names = set()
    for line in run.stdout.decode("utf-8", "replace").splitlines():
        parts = line.split()
        if len(parts) >= 2 and len(parts[0]) == 6 and parts[0][0] == "A":
            names.add(parts[1])
    return frozenset(names)


def encoder_for(ffmpeg: str, fmt: str) -> str:
    available = encoders_of(ffmpeg)
    for name in TARGETS[fmt].encoders:
        if not available or name in available:
            return name
    raise AudioError(f"this ffmpeg has no {fmt} encoder ({' / '.join(TARGETS[fmt].encoders)})")


def convert_command(ffmpeg: str, source: Path, target: Path, fmt: str, options: dict) -> list[str]:
    """The ffmpeg command of a conversion (options: bitrate_kbps, sample_rate, channels, bit_depth, start, end,
    normalize, keep_cover)."""
    spec = TARGETS[fmt]
    start, end = parse_time(options.get("start")), parse_time(options.get("end"))
    if start is not None and end is not None and end <= start:
        raise AudioError("end must come after start")
    command = [ffmpeg, "-nostdin", "-hide_banner", "-v", "error", "-n"]
    if start is not None:
        command += ["-ss", f"{start:.3f}"]
    command += ["-i", str(source)]
    if end is not None:
        command += ["-t", f"{end - (start or 0.0):.3f}"]
    keep_cover = bool(options.get("keep_cover", True)) and spec.cover
    command += ["-map", "0:a:0"]
    if keep_cover:
        command += ["-map", "0:v?", "-c:v", "copy", "-disposition:v", "attached_pic"]
    else:
        command += ["-vn"]
    command += ["-map_metadata", "0"]
    codec = encoder_for(ffmpeg, fmt)
    depth = options.get("bit_depth")
    if depth and fmt in PCM_DEPTHS:
        if int(depth) not in PCM_DEPTHS[fmt]:
            raise AudioError(f"bit_depth for {fmt}: 16, 24 or 32")
        codec = PCM_DEPTHS[fmt][int(depth)]
    elif depth and fmt == "flac":
        command += ["-sample_fmt", "s16" if int(depth) <= 16 else "s32"]
    command += ["-c:a", codec]
    bitrate = options.get("bitrate_kbps")
    if bitrate and not spec.lossless:
        bitrate = int(bitrate)
        if not 8 <= bitrate <= 512:
            raise AudioError("bitrate_kbps must be between 8 and 512")
        command += ["-b:a", f"{bitrate}k"]
    elif spec.default_kbps:
        command += ["-b:a", f"{spec.default_kbps}k"]
    elif fmt == "ogg":
        command += ["-q:a", "5"]
    if options.get("sample_rate"):
        rate = int(options["sample_rate"])
        if not 8000 <= rate <= 192000:
            raise AudioError("sample_rate must be between 8000 and 192000")
        command += ["-ar", str(rate)]
    if options.get("channels"):
        channels = int(options["channels"])
        if channels not in (1, 2):
            raise AudioError("channels: 1 (mono) or 2 (stereo)")
        command += ["-ac", str(channels)]
    if options.get("normalize"):
        command += ["-af", LOUDNORM]
    if fmt in ("m4a", "alac"):
        command += ["-movflags", "+faststart"]
    for key, value in (options.get("metadata") or {}).items():
        command += ["-metadata", f"{key}={value}"]
    command.append(str(target))
    return command


def run_ffmpeg(command: list[str], target: Path, timeout_s: float, prefix: list[str] | None = None) -> None:
    try:
        run = processes.run([*(prefix or []), *command], capture_output=True, timeout=timeout_s, check=False)
    except subprocess.TimeoutExpired as exc:
        target.unlink(missing_ok=True)                    # our own partial output, never a user file
        raise AudioError(f"ffmpeg did not finish in {timeout_s:.0f} s") from exc
    except processes.ProcessCancelled:                   # stopped: the half-written file is ours too
        target.unlink(missing_ok=True)
        raise
    except OSError as exc:
        raise AudioError(f"ffmpeg not started: {exc}") from exc
    if run.returncode != 0 or not target.is_file() or target.stat().st_size == 0:
        if target.is_file() and target.stat().st_size == 0:
            target.unlink(missing_ok=True)
        message = run.stderr.decode("utf-8", "replace").strip()[-600:]
        raise AudioError(f"ffmpeg failed: {message or f'exit code {run.returncode}'}")


def convert(ffmpeg: str, source: Path, target: Path, fmt: str, options: dict, timeout_s: float,
            prefix: list[str] | None = None) -> list[str]:
    """Writes target (a new file); returns the command (without the sandbox prefix) for the report."""
    if target.exists():
        raise AudioError(f"{target} exists: not overwritten")
    command = convert_command(ffmpeg, source, target, fmt, options)
    run_ffmpeg(command, target, timeout_s, prefix)
    return command


def safe_name(text: str, limit: int = 80) -> str:
    cleaned = re.sub(r"[^\w\- .,'()&]+", "_", text).strip(" ._")
    return cleaned[:limit] or "track"
