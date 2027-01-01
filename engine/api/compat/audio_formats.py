"""
Audio and transcript formats of the /v1 audio endpoints (UNS-21, audio.py), OpenAI API spec 2.3.0:

  SPEECH_FORMATS        response_format of /v1/audio/speech -> (media type, ffmpeg output arguments); "wav" is what
                        the voices make (no conversion), "pcm" is raw 16-bit little-endian mono at 24 kHz as the spec
                        says; the others go through ffmpeg (a local program, offline)
  convert(wav, fmt)     the WAV converted, or ConversionUnavailable when ffmpeg is missing or fails
  srt(segments) / vtt(segments)   subtitles of timed segments [(start s, end s, text)]
  verbose(...)          the verbose_json body: task, language, duration, text, segments, words
"""

from __future__ import annotations

import asyncio

from engine.core.platform import spawn
from engine.core.platform.os_support import new_session_options
from engine.core.platform.processes import communicate

SPEECH_FORMATS: dict[str, tuple[str, tuple[str, ...]]] = {
    "mp3": ("audio/mpeg", ("-f", "mp3")),
    "opus": ("audio/ogg", ("-c:a", "libopus", "-f", "ogg")),
    "aac": ("audio/aac", ("-c:a", "aac", "-f", "adts")),
    "flac": ("audio/flac", ("-f", "flac")),
    "wav": ("audio/wav", ()),
    "pcm": ("audio/pcm", ("-ar", "24000", "-ac", "1", "-f", "s16le")),
}
TRANSCRIPT_FORMATS = ("json", "text", "srt", "vtt", "verbose_json")
CONVERSION_TIMEOUT_S = 120


class ConversionUnavailable(Exception):
    """The asked audio format cannot be made here (ffmpeg missing or failing): WAV still works."""


async def convert(wav: bytes, audio_format: str) -> bytes:
    arguments = SPEECH_FORMATS[audio_format][1]
    if not arguments:
        return wav
    try:
        process = await spawn.start(                    # off the loop (PERF1): one per converted request
            "ffmpeg", "-loglevel", "error", "-i", "pipe:0", *arguments, "pipe:1",
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
            **new_session_options())
    except OSError as exc:
        raise ConversionUnavailable(f"{audio_format} needs ffmpeg, not found on this computer: ask for wav") from exc
    output, errors = await communicate(process, input=wav, timeout=CONVERSION_TIMEOUT_S)
    if process.returncode != 0 or not output:
        detail = (errors or b"").decode(errors="replace").strip()[:300]
        raise ConversionUnavailable(f"ffmpeg could not make {audio_format}: {detail or 'no output'}")
    return output


def _clock(seconds: float, separator: str) -> str:
    milliseconds = max(0, int(round(seconds * 1000)))
    hours, rest = divmod(milliseconds, 3_600_000)
    minutes, rest = divmod(rest, 60_000)
    whole, millis = divmod(rest, 1000)
    return f"{hours:02d}:{minutes:02d}:{whole:02d}{separator}{millis:03d}"


def srt(segments: list[tuple[float, float, str]]) -> str:
    blocks = [f"{number}\n{_clock(start, ',')} --> {_clock(end, ',')}\n{text}\n"
              for number, (start, end, text) in enumerate(segments, start=1)]
    return "\n".join(blocks)


def vtt(segments: list[tuple[float, float, str]]) -> str:
    blocks = [f"{_clock(start, '.')} --> {_clock(end, '.')}\n{text}\n" for start, end, text in segments]
    return "WEBVTT\n\n" + "\n".join(blocks)


def verbose(segments: list[tuple], language: str, words: bool) -> dict:
    """verbose_json from timed segments [(start, end, text)] or, with words, [(start, end, text, [(s, e, word)])]."""
    body_segments = [{"id": index, "seek": 0, "start": round(float(item[0]), 3), "end": round(float(item[1]), 3),
                      "text": item[2], "tokens": [], "temperature": 0.0, "avg_logprob": 0.0,
                      "compression_ratio": 0.0, "no_speech_prob": 0.0} for index, item in enumerate(segments)]
    body = {"task": "transcribe", "language": language or "",
            "duration": round(float(segments[-1][1]), 3) if segments else 0.0,
            "text": " ".join(item[2] for item in segments).strip(), "segments": body_segments}
    if words:
        body["words"] = [{"word": str(word).strip(), "start": round(float(start), 3), "end": round(float(end), 3)}
                         for item in segments for start, end, word in (item[3] if len(item) > 3 else [])]
    return body
