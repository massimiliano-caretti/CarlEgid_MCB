"""
OpenAI-compatible audio endpoints (UNS-21), OpenAI API spec 2.3.0 (v1_shapes.py), through CarlEgid's own voice
engines (the same services.tts / services.stt as the speech routes and the text_to_audio / transcribe_audio tools):

  POST /v1/audio/speech           {model, input (<= 4096 characters), voice, response_format, speed (0.25-4)}
                                  -> the audio bytes; voice: an installed Piper / Kokoro voice by name, else the
                                  default voice (an OpenAI voice name such as "alloy" reads with it); formats in
                                  audio_formats.SPEECH_FORMATS (wav as made, the others through ffmpeg); the X-Voice
                                  header names the voice that read. stream_format "sse" is not offered (400).
                                  The audio carries the machine-readable "AI-generated" mark (engine/storage/
                                  ai_mark.py; wav, mp3, flac, opus: raw aac and pcm have no place for it).
  POST /v1/audio/transcriptions   multipart {file, model, language, prompt, response_format, temperature,
                                  timestamp_granularities[]} -> json {text} | text | srt | vtt | verbose_json;
                                  faster-whisper's fast model, or its accurate one when `model` names it and it is on
                                  disk. The model is never downloaded here: while it is missing the answer is 503 and
                                  the owner allows the one-time download from the microphone button (D80).

The network limits of the speech routes hold (engine/api/network_limits.py: text length, audio size, one heavy job
at a time per network user); recognition on CUDA takes shared GPU use (gpu_admission.speech_slot). Prompt and
temperature are accepted and not used (the engines take neither).
"""

from __future__ import annotations

import asyncio
import logging

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse, PlainTextResponse, Response

from engine.api.compat import audio_formats
from engine.api.compat.common import check_api_key, check_raw_model_access, json_object_body
from engine.api.compat.gpu_admission import caller_access, speech_slot
from engine.api.compat.v1_shapes import invalid, note_usage, unavailable
from engine.api.dependencies import get_services, read_upload
from engine.api.disconnect import answer_unless_disconnected
from engine.api.network_limits import audio_max_bytes, check_tts_text
from engine.core.service_views import CompatMedia
from engine.llm.context.context_builder.tokens import estimate_text_tokens
from engine.storage import ai_mark

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/v1", tags=["OpenAI compatibility"])

MAX_SPEECH_CHARS = 4096                       # the spec's longest input
MAX_AUDIO_BYTES = 200 * 1024 * 1024           # as /api/speech/transcribe (network users: server.network_audio_max_mb)
SPEED_RANGE = (0.25, 4.0)
MARK_SUFFIX = {"wav": ".wav", "mp3": ".mp3", "flac": ".flac", "opus": ".ogg"}    # aac (ADTS) and pcm: no tags

TRANSCRIPTION_FORM = {"requestBody": {"required": True, "content": {"multipart/form-data": {"schema": {
    "type": "object", "required": ["file"], "properties": {
        "file": {"type": "string", "format": "binary"}, "model": {"type": "string"},
        "language": {"type": "string"}, "prompt": {"type": "string"},
        "response_format": {"type": "string", "enum": list(audio_formats.TRANSCRIPT_FORMATS)},
        "temperature": {"type": "number"},
        "timestamp_granularities[]": {"type": "array", "items": {"type": "string", "enum": ["word", "segment"]}}}}}}}}


# ---------------------------------------------------------------------------
# Speech
# ---------------------------------------------------------------------------

def speech_voice(tts, requested) -> str | None:
    """An installed voice named by the client, else None (the default voice reads). Blocking (the first listing asks
    the voice environment whether Kokoro is installed, a subprocess): call it in a thread."""
    try:
        installed = tts.available_voices()
    except Exception:                         # the voices folder unreadable: the default voice
        return None
    return requested if isinstance(requested, str) and requested in installed else None


@router.post("/audio/speech", response_class=Response)
async def audio_speech(request: Request, services: CompatMedia = Depends(get_services)):
    check_api_key(request, services)
    body = await json_object_body(request)
    check_raw_model_access(request)
    text = body.get("input")
    if not isinstance(text, str) or not text.strip():
        return invalid("input is required", "input")
    if len(text) > MAX_SPEECH_CHARS:
        return invalid(f"input is longer than {MAX_SPEECH_CHARS} characters", "input")
    audio_format = body.get("response_format") or "mp3"
    if audio_format not in audio_formats.SPEECH_FORMATS:
        return invalid("response_format must be one of " + ", ".join(audio_formats.SPEECH_FORMATS), "response_format")
    if (body.get("stream_format") or "audio") != "audio":
        return invalid("stream_format must be audio", "stream_format")
    speed = body.get("speed", 1.0)
    if isinstance(speed, bool) or not isinstance(speed, (int, float)) or not SPEED_RANGE[0] <= speed <= SPEED_RANGE[1]:
        return invalid("speed must be between 0.25 and 4.0", "speed")
    tts = getattr(services, "tts", None)
    if tts is None:
        return unavailable("Speech synthesis is off on this CarlEgid")
    access = caller_access(request)
    check_tts_text(services.settings, access, text)
    voice = await asyncio.to_thread(speech_voice, tts, body.get("voice"))
    try:
        async with speech_slot(services, access, recognition=False):
            wav = await answer_unless_disconnected(request, asyncio.to_thread(tts.synthesize, text, voice, float(speed)))
            if not isinstance(wav, (bytes, bytearray)):      # the client went away
                return wav
            audio = await audio_formats.convert(bytes(wav), audio_format)
    except audio_formats.ConversionUnavailable as exc:
        return invalid(str(exc), "response_format")
    except FileNotFoundError as exc:                         # no voice installed at all
        return unavailable(f"No voice can read here: {exc}")
    audio = await asyncio.to_thread(ai_mark.marked, audio, MARK_SUFFIX.get(audio_format, ""), services.settings,
                                    access.owner)
    note_usage(request, estimate_text_tokens(text), 0)             # the text read, as the monitor's tokens
    return Response(content=audio, media_type=audio_formats.SPEECH_FORMATS[audio_format][0],
                    headers={"X-Voice": voice or "default"})


# ---------------------------------------------------------------------------
# Transcription
# ---------------------------------------------------------------------------

def _quality(stt, requested: str) -> str:
    from engine.assistant.speech.speech_to_text import ACCURATE, FAST

    accurate = stt.model_name(ACCURATE)
    if accurate and requested in (accurate, "accurate") and stt.model_available(ACCURATE):
        return ACCURATE
    return FAST


def _granularities(form) -> set[str]:
    return {str(value) for key in ("timestamp_granularities[]", "timestamp_granularities")
            for value in form.getlist(key)}


def _transcribe(stt, data: bytes, language: str | None, quality: str, response_format: str, words: bool):
    """The engine's call for the asked format (blocking: run in a thread)."""
    if response_format in ("json", "text"):
        return stt.transcribe(data, language, quality=quality)
    if words:
        return stt.transcribe_words(data, language, quality=quality)
    return stt.transcribe_segments(data, language, quality=quality)


def _answer(result, response_format: str, language: str, words: bool):
    if response_format == "json":
        return JSONResponse({"text": result})
    if response_format == "text":
        return PlainTextResponse(result)
    segments = [(item[0], item[1], item[2]) for item in result]
    if response_format == "srt":
        return PlainTextResponse(audio_formats.srt(segments))
    if response_format == "vtt":
        return PlainTextResponse(audio_formats.vtt(segments), media_type="text/vtt")
    return JSONResponse(audio_formats.verbose(result if words else segments, language, words))


@router.post("/audio/transcriptions", openapi_extra=TRANSCRIPTION_FORM)
async def audio_transcriptions(request: Request, services: CompatMedia = Depends(get_services)):
    check_api_key(request, services, allow_form=True)       # the key is checked before the upload is read
    check_raw_model_access(request)
    stt = getattr(services, "stt", None)
    if stt is None:
        return unavailable("Speech recognition is off on this CarlEgid")
    access = caller_access(request)
    try:
        form = await request.form(max_files=1, max_fields=20)
    except Exception as exc:                                 # not multipart, or a malformed body
        raise HTTPException(status_code=400, detail="Send the audio as multipart/form-data with a file field") from exc
    request.state.v1_model = str(form.get("model") or "")      # the API monitor's model (a form, not JSON)
    try:
        upload = form.get("file")
        if upload is None or isinstance(upload, str):
            return invalid("file is required", "file")
        response_format = str(form.get("response_format") or "json")
        if response_format not in audio_formats.TRANSCRIPT_FORMATS:
            return invalid("response_format must be one of " + ", ".join(audio_formats.TRANSCRIPT_FORMATS),
                           "response_format")
        data = await read_upload(upload, audio_max_bytes(services.settings, access, MAX_AUDIO_BYTES))
    finally:
        await form.close()
    if not data:
        return invalid("file is empty", "file")
    on_disk = await asyncio.to_thread(stt.fast_model_on_disk)      # imports faster-whisper the first time
    if not on_disk:
        return unavailable(f"The speech recognition model {stt.model_name()} is not on this computer yet: the owner "
                           "allows its one-time download from CarlEgid's microphone button")
    language = str(form.get("language") or "").strip() or None
    words = "word" in _granularities(form) and response_format == "verbose_json"
    quality = await asyncio.to_thread(_quality, stt, str(form.get("model") or ""))
    async with speech_slot(services, access, recognition=True):
        result = await answer_unless_disconnected(request, asyncio.to_thread(
            _transcribe, stt, data, language, quality, response_format, words))
    if isinstance(result, Response):                         # the client went away
        return result
    note_usage(request, 0, estimate_text_tokens(result if isinstance(result, str)
                                                else " ".join(item[2] for item in result)))
    return _answer(result, response_format, language or "", words)
