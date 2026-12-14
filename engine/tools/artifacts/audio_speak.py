"""
The speech step of an audio summary AppliCE (kinds/audiosummary.py), run by artifact_publish (kind_steps.py) on the
files about to be published: the script read aloud by CarlEgid's own text-to-speech, ONE neutral narrator voice,
sentence by sentence, then the audio marked as AI-generated and stored next to the script with its timing.

    files, note = await spoken(files, context, current_files)

  news            in a turn about news or real events (factual_requests.about_news) the script has already been held
                  to the headlines read in this chat (news_check.py, faithful_news); with no headline read the summary
                  is refused: a voice telling the news from memory would tell what nobody reported
  the voice       a Piper voice of the script's language (its 'language:' line, else the words it uses), else the
                  default one: never a saved (cloned) voice, never two voices; speaker labels of a dialogue were
                  removed by the kind's parser
  one at a time   the engine's one synthesis lock (runtime/speech.py): the voice studio's jobs and this step queue
  the audio       summary.mp3 (ffmpeg, mono 48 kb/s) or summary.wav (16 kHz when it would be too large), ALWAYS
                  marked as AI-generated in its metadata (engine/storage/ai_mark.py): the file is kept in the AppliCE
                  and may be shared, like the voices' cached previews; not published when the mark is missing
  timing          audiosummary.json (audiosummary_text.timing): the start and end of every sentence, the waveform,
                  the script's signature
"""

from __future__ import annotations

import asyncio
import base64
import io
import json
import logging
import time
import wave
from pathlib import Path
from typing import Any

import numpy as np

from engine.assistant import faithful_news
from engine.assistant.artifacts.kinds.audiosummary_text import (MAX_CHARS, PEAKS, parse, pauses, sentences,
                                                                signature)
from engine.assistant.factual_requests import about_news
from engine.core.i18n import msg
from engine.core.service_views import MediaBackends

logger = logging.getLogger(__name__)

ENTRY, TIMING = "audiosummary.md", "audiosummary.json"
AUDIO_PATHS = ("summary.mp3", "summary.wav")
MAX_WAV_BYTES = 15 * 1024 * 1024        # under the per-file limit of a page (kinds/base.py MAX_SOURCE_BYTES)
SMALL_RATE = 16000
MP3_ARGUMENTS = ["-ac", "1", "-codec:a", "libmp3lame", "-b:a", "48k"]
NEWS_WITHOUT_HEADLINES = (
    "Not spoken: an audio summary of news says only what the headlines read in this chat say, and none was read. "
    "Read the news first (search them), then publish the summary from those headlines; never tell news from memory")


class Refused(Exception):
    """The summary is not spoken; the message says why, for the model."""


def _request(context: Any) -> str:
    return str(getattr(getattr(context, "delegation", None), "request_text", "") or "")


def _voice(settings: Any, language: str) -> tuple[str | None, str]:
    """(the Piper voice to read with: None = the default one, the language it speaks or "")."""
    speech = getattr(settings, "speech", None)
    configured = dict(getattr(speech, "tts_voices", {}) or {})
    default = str(getattr(speech, "tts_default_voice", "") or "") or None
    spoken = {name: Path(str(path)).name[:2].lower() for name, path in configured.items()}
    if default in spoken and spoken[default] == language:
        return default, language
    for name, code in spoken.items():
        if code == language and Path(str(configured[name])).expanduser().is_file():
            return name, language
    return default, spoken.get(default or "", "")


def _silence(seconds: float, rate: int = 22050) -> bytes:
    from engine.assistant.artifacts.runtime.speech_audio import encode
    return encode(np.zeros(max(1, int(rate * seconds)), dtype=np.float32), rate)


def _smaller(wav: bytes) -> bytes:
    """The joined WAV (mono, 16 bits: speech_audio.encode) at SMALL_RATE, so a long summary still fits a page."""
    from engine.assistant.artifacts.runtime.speech_audio import encode
    with wave.open(io.BytesIO(wav)) as source:
        rate, frames = source.getframerate(), source.readframes(source.getnframes())
    data = np.frombuffer(frames, dtype="<i2").astype(np.float32) / 32768.0
    count = max(1, int(round(len(data) * SMALL_RATE / rate)))
    return encode(np.interp(np.linspace(0, len(data) - 1, count), np.arange(len(data)), data), SMALL_RATE)


async def _synthesized(services: MediaBackends, lines: list[str], voice: str | None, language: str,
                       status: Any = None) -> list[bytes]:
    from engine.assistant.artifacts.runtime import speech
    from engine.assistant.speech.text_to_speech import markdown_to_speech_text

    tts = getattr(services, "tts", None)
    if tts is None:
        raise Refused("Not spoken: text-to-speech is not available on this computer (Settings > Voice); the script "
                      "was not published either")
    if status is not None:
        await status(msg("Synthesizing the audio"))
    wavs = []
    async with speech._lock():                  # the engine's one synthesis at a time (the voice studio's queue too)
        for line in lines:
            text = markdown_to_speech_text(line, language or None).strip()
            wavs.append(await asyncio.to_thread(tts.synthesize, text, voice) if text else _silence(0.2))
    return wavs


def _timing(wavs: list[bytes], gaps: list[float], audio: str, data: dict, wav: bytes) -> dict:
    from engine.assistant.artifacts.runtime.speech_audio import info, peaks
    cues, at = [], 0.0
    for index, piece in enumerate(wavs):
        length = info(piece)[0]
        cues.append([round(at, 3), round(at + length, 3)])
        at += length + (gaps[index] if index < len(wavs) - 1 else 0.0)
    return {"sig": signature(data), "audio": audio, "duration": round(info(wav)[0], 3), "cues": cues,
            "peaks": peaks(wav, PEAKS)}


def _encoded(wav: bytes) -> tuple[str, bytes]:
    from engine.assistant.artifacts.runtime.speech_audio import convert
    from engine.storage import ai_mark
    from engine.storage.ai_mark_formats import MARKER

    mp3 = convert(wav, ".wav", MP3_ARGUMENTS, ".mp3")
    path, data = ("summary.mp3", mp3) if mp3 else ("summary.wav", wav if len(wav) <= MAX_WAV_BYTES else _smaller(wav))
    data = ai_mark.mark_bytes(data, Path(path).suffix)            # always: kept in the AppliCE, maybe shared (LC-1)
    if MARKER not in data:
        raise Refused("Not spoken: the audio could not be marked as AI-generated, so nothing was published")
    return path, data


async def spoken(files: list[dict], context: Any, current_files: list[str] | tuple[str, ...] = ()) \
        -> tuple[list[dict], str]:
    entry = next((item for item in files if item.get("path") == ENTRY and isinstance(item.get("content"), str)), None)
    if entry is None:
        return files, ""
    if about_news(_request(context)) and not faithful_news.recent(str(getattr(context, "conversation_id", "") or "")):
        raise Refused(NEWS_WITHOUT_HEADLINES)
    data = parse(entry["content"])
    lines = sentences(data)
    if not lines:
        return files, ""                         # the kind's validation says what is missing
    if sum(len(line) + 1 for line in lines) > MAX_CHARS:
        raise Refused(f"Not spoken: {ENTRY} has more than {MAX_CHARS} characters to read (about seven minutes): "
                      "shorten the summary")
    from engine.assistant.language.voice_words import language_of
    services = getattr(context, "services", None)
    language = data["language"] or language_of(" ".join(lines)) or "it"
    voice, speaks = _voice(getattr(services, "settings", None), language)
    started = time.monotonic()
    try:
        wavs = await _synthesized(services, lines, voice, speaks or language, getattr(context, "status", None))
        from engine.assistant.artifacts.runtime.speech_audio import join
        gaps = pauses(data)
        wav = await asyncio.to_thread(join, wavs, gaps)
        path, audio = await asyncio.to_thread(_encoded, wav)
        found = await asyncio.to_thread(_timing, wavs, gaps, path, data, wav)
    except Refused:
        raise
    except Exception as error:                   # a voice missing or failing: said to the model, nothing published
        logger.warning("audio summary not spoken: %s: %s", type(error).__name__, error)
        raise Refused(f"Not spoken: the text-to-speech failed ({type(error).__name__}: {str(error)[:160]})") from None
    made = [item for item in files if item.get("path") not in (TIMING, *AUDIO_PATHS)]
    made.append({"path": path, "base64": base64.b64encode(audio).decode("ascii")})
    made.append({"path": TIMING, "content": json.dumps(found, separators=(",", ":"))})
    made += [{"path": other, "content": None} for other in AUDIO_PATHS if other != path and other in current_files]
    minutes, seconds = divmod(int(round(found["duration"])), 60)
    note = (f"\nRead aloud by CarlEgid's text-to-speech in one voice: {len(lines)} sentences, {minutes}:{seconds:02d}, "
            f"{path}, marked as AI-generated; the page says it is an AI-generated voice "
            f"({time.monotonic() - started:.0f} s).")
    if speaks and speaks != language:
        note += f" No voice speaks '{language}' here: the {speaks} voice read it; say so to the user."
    if data["dialogue"]:
        note += " The speaker labels were removed: one narrator reads it, never a dialogue of invented hosts."
    return made, note


__all__ = ["NEWS_WITHOUT_HEADLINES", "Refused", "spoken"]
