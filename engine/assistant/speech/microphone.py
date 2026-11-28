"""
One short capture through this computer's default microphone, kept in memory and dropped by the caller (the
listen_here tool, the home-safety voice check). Reuses engine/domains/everyday/cameras: the ffmpeg lookup of
local_webcam.py and the runner of ffmpeg.py.

    sources(binary)             ffmpeg input arguments for the default microphone, best first (per OS)
    capture(seconds, timeout)   mono 16 kHz s16le PCM of `seconds`; MicrophoneUnavailable with the reason when no
                                source gave sound
    level_dbfs(pcm)             RMS level in dBFS of s16le PCM, DC offset removed (silence = SILENCE_DBFS)

Never a recording kept, never a transcription here.
"""

from __future__ import annotations

import array
import math
import platform
import re
import sys

RATE = 16000
SILENCE_DBFS = -90.0
CAPTURE_TIMEOUT_S = 20.0


class MicrophoneUnavailable(RuntimeError):
    """ffmpeg or the microphone is missing, busy or gave nothing."""


async def sources(binary: str) -> list[list[str]]:
    """ffmpeg input arguments for the default microphone, best first."""
    system = platform.system()
    if system == "Linux":
        return [["-f", "pulse", "-i", "default"], ["-f", "alsa", "-i", "default"]]
    if system == "Darwin":
        return [["-f", "avfoundation", "-i", ":0"]]           # the first use asks the macOS microphone permission
    if system == "Windows":
        from engine.domains.everyday.cameras import local_webcam

        _, text = await local_webcam._run([binary, "-hide_banner", "-list_devices", "true", "-f", "dshow", "-i",
                                           "dummy"], 10)
        return [["-f", "dshow", "-i", f"audio={name}"] for name in re.findall(r'"([^"]+)"\s*\(audio\)', text)]
    return []


async def capture(seconds: float, timeout: float = CAPTURE_TIMEOUT_S) -> bytes:
    """Mono 16 kHz s16le PCM of `seconds` from the default microphone (the camera lease's "microphone" user)."""
    from engine.domains.everyday.cameras import ffmpeg as camera_ffmpeg
    from engine.domains.everyday.cameras import lease, local_webcam

    try:
        binary = local_webcam._ffmpeg()
    except local_webcam.WebcamError as error:
        raise MicrophoneUnavailable(str(error).replace("the webcam", "the microphone")) from None
    found = await sources(binary)
    if not found:
        raise MicrophoneUnavailable("no microphone found on this computer")
    errors: list[str] = []
    async with lease.user("microphone"):
        for source in found:
            args = [binary, *camera_ffmpeg.BASE, *source, "-t", f"{seconds:g}", "-vn", "-ac", "1", "-ar", str(RATE),
                    "-f", "s16le", "pipe:1"]
            try:
                data = await camera_ffmpeg.run(args, max(timeout, seconds + 10))
            except camera_ffmpeg.FfmpegError as error:
                errors.append(str(error))
                continue
            if data:
                return data
            errors.append("no data")
    raise MicrophoneUnavailable("the microphone gave no sound: " + "; ".join(errors)[-200:])


def level_dbfs(pcm: bytes) -> float:
    """RMS level in dBFS of s16le PCM, DC offset removed; a full-scale square wave is 0 dBFS."""
    values = array.array("h")
    values.frombytes(pcm[: len(pcm) - len(pcm) % 2])
    if sys.byteorder == "big":
        values.byteswap()
    if not values:
        return SILENCE_DBFS
    mean = sum(values) / len(values)
    rms = math.sqrt(sum((x - mean) ** 2 for x in values) / len(values)) / 32768.0
    return max(SILENCE_DBFS, 20 * math.log10(rms)) if rms > 0 else SILENCE_DBFS


__all__ = ["CAPTURE_TIMEOUT_S", "MicrophoneUnavailable", "RATE", "SILENCE_DBFS", "capture", "level_dbfs", "sources"]
