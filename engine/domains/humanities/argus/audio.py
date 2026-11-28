"""
analyze_audio (docs/ARGUS.md section 7): CarlEgid's own transcription path (engine/assistant/speech/speech_to_text.py
SpeechToText: faster-whisper, local files only, audio decoded by ffmpeg or PyAV), the delivery measures of
prosody.py, then the text pipeline on the transcript; every quote also gets its time in the recording, and a finding
delivered with emphasis says so.

  FORMATS   mp3, wav, ogg / oga / opus, m4a / aac, flac, webm, and the audio track of mp4 / mkv / mov
  quality   "auto" (default: the accurate model when it is on this computer, for maximum rigour, else the fast one),
            "fast", "accurate". The accurate model is never downloaded; the fast one only with the user's OK in a chat.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

from engine.domains.humanities.argus import prosody
from engine.domains.humanities.argus.gateway import Gateway
from engine.domains.humanities.argus.pipeline import ArgusConfig, analyse

FORMATS = (".mp3", ".wav", ".wave", ".ogg", ".oga", ".opus", ".m4a", ".aac", ".flac", ".webm", ".mp4", ".mkv",
           ".mov")
MAX_BYTES = 500 * 1024 * 1024


class AudioError(ValueError):
    pass


def quality_for(stt, requested: str) -> str:
    from engine.assistant.speech.speech_to_text import ACCURATE, FAST

    if requested == "fast":
        return FAST
    available = getattr(stt, "model_available", None)
    accurate_ok = bool(callable(available) and available(ACCURATE) and not stt.uses_fast_model(ACCURATE))
    if requested == "accurate" and not accurate_ok:
        raise AudioError(f"the accurate speech model ({stt.model_name(ACCURATE) or 'none set'}) is not on this "
                         "computer (it is never downloaded): use quality='fast'")
    return ACCURATE if accurate_ok else FAST


def transcript_of(segments: list) -> tuple[str, list[tuple[int, int, float, float, str]]]:
    """The transcript (one line per segment) and each word's (char start, char end, start s, end s, word)."""
    lines, words, offset = [], [], 0
    for _start, _end, text, timed in segments:
        line = " ".join(str(text).split())
        cursor = 0
        for w_start, w_end, word in timed:
            token = str(word).strip()
            position = line.find(token, cursor) if token else -1
            if position >= 0:
                words.append((offset + position, offset + position + len(token), float(w_start), float(w_end), token))
                cursor = position + len(token)
        lines.append(line)
        offset += len(line) + 1
    return "\n".join(lines), words


def _times(report: dict, words: list[tuple[int, int, float, float, str]], markers: list[dict]) -> None:
    """Adds start_s / end_s to every quote, and `delivered_with_emphasis` to findings whose quote holds a marker."""
    emphasised = {m["index"] for m in markers}
    for finding in report.get("detected_techniques", []):
        hit = False
        for quote in finding.get("quotes", []):
            inside = [(i, w) for i, w in enumerate(words) if w[0] < quote["end"] and w[1] > quote["start"]]
            if inside:
                quote["start_s"], quote["end_s"] = round(inside[0][1][2], 2), round(inside[-1][1][3], 2)
                hit = hit or any(i in emphasised for i, _ in inside)
        finding["delivered_with_emphasis"] = hit


def transcribe(stt, data: bytes, language: str | None, quality: str) -> list:
    """Blocking (run it in a thread): Whisper's timed segments with their timed words."""
    return stt.transcribe_words(data, language, quality=quality)


async def analyse_audio(path: Path, stt, gateway: Gateway | None, *, config: ArgusConfig | None = None,
                        depth: str = "full", language: str = "", title: str = "", quality: str = "auto",
                        speech_language: str | None = None) -> dict:
    if path.suffix.lower() not in FORMATS:
        raise AudioError(f"{path.name}: Argus reads audio as {', '.join(FORMATS)}")
    if path.stat().st_size > MAX_BYTES:
        raise AudioError(f"{path.name} is larger than {MAX_BYTES // 1024 // 1024} MB")
    from engine.assistant.speech.speech_to_text import decode_audio

    chosen = quality_for(stt, quality)
    data = await asyncio.to_thread(path.read_bytes)
    segments = await asyncio.to_thread(transcribe, stt, data, speech_language, chosen)
    text, words = transcript_of(segments)
    if not text.strip():
        raise AudioError(f"no speech was recognised in {path.name}")
    samples = await asyncio.to_thread(decode_audio, data)
    delivery = await asyncio.to_thread(prosody.measure, samples, [prosody.Word(w[2], w[3], w[4]) for w in words])
    report = await analyse(text, gateway, config=config, depth=depth, language=language, title=title or path.name,
                           source={"kind": "audio", "file": path.name})
    _times(report, words, delivery["emphasis_markers"])
    report["audio"] = {"file": path.name, "transcript": text, "transcription_quality": chosen,
                       "speech_model": stt.model_name(chosen), "delivery": delivery}
    report["method"]["passes"] = ["transcription (Whisper)", "prosody"] + report["method"]["passes"]
    return report
