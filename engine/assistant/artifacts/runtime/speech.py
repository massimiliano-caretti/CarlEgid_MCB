"""
Text to speech inside an artifact (the `speech` capability): the voice studio page (kind "voice") and any page that
declares {"speech": true} reads text aloud with CarlEgid's voices, and its owner clones a voice from a sample.

  voices      every voice this viewer may use (speech_voices.py): Piper, every Kokoro voice on this computer and,
              for the artifact's owner only, his saved voices; the limits the page shows
  speak       a job, not an answer: the text split by paragraph and sentence (speech_audio.pieces), synthesised piece
              by piece, joined, kept in the artifact's asset store (wav, or mp3 when ffmpeg is there) with its
              duration and waveform. ONE synthesis runs at a time in the whole engine (a queue: the GPU / CPU is
              shared with the chat), the page polls job(id) for its place in the queue and the pieces done; the
              result names each paragraph's [start, end] seconds ("paragraphs"). With "base" (an audio of the
              artifact), "paragraphs" (its spans) and "paragraph" (an index), the text is that one paragraph: it is
              said again and spliced into a copy of the base audio, the rest kept as it was (a new asset). The
              script's pause markers ('[pause 1s]', speech_audio.marked_pieces) become silence, never words; the
              page's own pronunciation list ("pronunciation": [{word, say, whole_word, match_case, on}], the format
              of the pronunciation dictionary, engine/assistant/speech/pronunciation_entries.py; no regular
              expressions) rewrites the words before the voice reads them, and CarlEgid's dictionary still applies
  cancel      the viewer's own job stopped: a waiting one never starts, a running one stops after its current piece
              (status "failed", error "Cancelled"); nothing is kept
  preview     the voice's own preview sentence, synthesised once and kept in memory (PREVIEW_CACHE), answered as a
              data: address (the page's policy allows data: audio; the asset store stays for real generations)
  clone       OWNER ONLY, with an explicit consent flag (refused without it): the sample checked (audio type and
              signature, 5-60 s of sound: speech_audio.check_sample) and saved exactly as the save_voice tool saves
              one (data/voices/<user>/<name>.wav + .json with consent_declared_at, plus the engine chosen for it),
              so speak_with_voice and the personas use it too. Chatterbox always marks its audio with an inaudible
              watermark
  engines     a saved voice speaks with Qwen3-TTS (the default for a new voice, 2026-11-16), Chatterbox (the
              voices saved before), or WhisperSpeech small / medium (experimental: small measured below Chatterbox on
              this machine, 2026-11-15) when that engine is on this computer (engine/assistant/speech/
              clone_engines.py); `voices` lists them with the reason one is missing, `speak` / `preview` take an
              "engine"; when another engine fails Chatterbox reads, and the job's result carries a "notice"
  delete_voice  OWNER ONLY: the saved voice moved to its folder's .trash/<time>/ (never removed outright)
  decide_shared OWNER ONLY: whether people he shares the artifact with may generate audio ("speech:shared", off
              until he allows it); they never see or use his cloned voices
  audio       a generated file of the asset store, as wav or mp3, for the page's download button

Limits: OWNER_MAX_CHARS characters per request for the owner of CarlEgid, server.network_tts_max_chars for anybody
else; SPEAK_PER_MINUTE / SPEAK_PER_HOUR per viewer and artifact; MAX_QUEUED jobs waiting in the engine and
MAX_QUEUED_PER_VIEWER per viewer. Everything runs offline (HF_HUB_OFFLINE in the voice helpers); nothing is installed.
`SYNTHESIZER(services, opened)` makes the backend (EngineSynthesizer); a test puts a fake one there.
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import re
import shutil
import time
import weakref
from collections import OrderedDict
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from engine.assistant.artifacts.runtime import SPEECH
from engine.assistant.artifacts.runtime import speech_audio as audio_tools
from engine.assistant.artifacts.runtime import speech_voices as catalogue
from engine.assistant.artifacts.runtime.access import Opened, RuntimeRefused, core, require, require_owner
from engine.assistant.artifacts.runtime.ask import PERMISSION_ALLOWED, AskLimiter, Permissions
from engine.assistant.speech import clone_engines
from engine.core.i18n import msg
from engine.core.ids import new_id, utc_now_iso
from engine.core.service_views import ChatMedia

logger = logging.getLogger(__name__)

OWNER_MAX_CHARS = 50_000
SPEAK_PER_MINUTE, SPEAK_PER_HOUR = 12, 200
PREVIEW_PER_MINUTE, PREVIEW_PER_HOUR = 30, 300
CLONE_PER_MINUTE, CLONE_PER_HOUR = 3, 20
MAX_QUEUED = 8
MAX_QUEUED_PER_VIEWER = 2
JOB_KEEP_S = 1800
PREVIEW_CACHE_SIZE = 48
CLONED_PIECE_CHARS = 120
SHARED_PERMISSION = "speech:shared"
FORMATS = ("wav", "mp3")
SPEED, PITCH, UNIT = (0.5, 2.0), (0.7, 1.4), (0.0, 1.0)
CONSENT_TEXT = "I have the right to use this voice: it is mine or its owner has given consent"
QUEUED, RUNNING, DONE, FAILED = "queued", "running", "done", "failed"
MAX_WORDS = 500                       # a page's own pronunciation list (pronunciation_entries.MAX_MINE)

SPEAK_LIMITER = AskLimiter(SPEAK_PER_MINUTE, SPEAK_PER_HOUR)
PREVIEW_LIMITER = AskLimiter(PREVIEW_PER_MINUTE, PREVIEW_PER_HOUR)
CLONE_LIMITER = AskLimiter(CLONE_PER_MINUTE, CLONE_PER_HOUR)


# ----- the synthesis backend ----------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Options:
    speed: float = 1.0
    pitch: float = 1.0
    exaggeration: float = 0.5
    cfg: float = 0.5
    language: str = "it"
    engine: str = clone_engines.CHATTERBOX       # saved voices only


class EngineSynthesizer:
    """CarlEgid's voices: Piper and Kokoro through the engine's TextToSpeech, the saved voices through the engine's
    one worker of their engine (engine/assistant/speech/cloned_voice.py speak_saved: Chatterbox reads when another
    engine fails, and `notice` then says so). `stt` gives Qwen3-TTS the words of its reference clip."""

    def __init__(self, tts: Any, data_dir: Path, user_id: str | None, cloned: Any = None, stt: Any = None):
        self.tts, self.data_dir, self.user_id = tts, Path(data_dir), user_id
        self._cloned = cloned
        self.stt = stt
        self.notice = ""                             # the last fallback to Chatterbox, said to the page

    def cloned(self, engine: str = clone_engines.CHATTERBOX) -> Any:
        if self._cloned is not None:                 # a test's worker
            return self._cloned
        from engine.assistant.speech.cloned_voice import shared_synthesizer
        return shared_synthesizer(engine)

    def kokoro_installed(self) -> bool:
        return bool(getattr(self.tts, "kokoro_installed", False))

    def engine_status(self) -> list[dict[str, Any]]:
        """Each saved-voice engine: {id, available, reason, best_for} (blocking checks: call it in a thread)."""
        rows = []
        for engine in clone_engines.ENGINES:
            if self._cloned is not None:             # a test's worker: an engine other than Chatterbox only when it says so
                ready = bool(self._cloned.installed) and (engine == clone_engines.CHATTERBOX
                                                          or bool(getattr(self._cloned, engine, False)))
                reason = "" if ready else clone_engines.ENVIRONMENT
            else:
                reason = "" if self.cloned(engine).installed else \
                    (clone_engines.missing(engine, self.settings()) or clone_engines.ENVIRONMENT)
            rows.append(clone_engines.row(engine, reason))
        return rows

    def settings(self) -> Any:
        from engine.core.settings import get_settings
        return get_settings()

    def cloning_available(self) -> bool:
        return any(row["available"] for row in self.engine_status())

    async def speak(self, voice: catalogue.Voice, text: str, options: Options) -> bytes:
        if voice.engine == catalogue.PIPER:
            return await asyncio.to_thread(self.tts.synthesize, text, voice.code, options.speed, options.pitch)
        if voice.engine == catalogue.KOKORO:
            return await asyncio.to_thread(self.tts.synthesize_kokoro, text, voice.code, options.speed, options.pitch)
        from engine.assistant.speech.cloned_voice import ClonedVoiceError, consented_reference, speak_saved
        try:
            reference = consented_reference(self.data_dir, self.user_id, voice.code)
        except ClonedVoiceError as exc:
            raise RuntimeRefused(403, msg("This saved voice has no declaration of consent")) from exc
        workers = None if self._cloned is None else self._test_worker
        transcribe = None if self.stt is None else self.stt.transcribe
        spoken = await speak_saved(reference, text, options.language, options.exaggeration, options.engine,
                                   options.cfg, transcribe, workers)
        if spoken.fallback_error:
            self.notice = msg("{engine} could not speak ({error}): Chatterbox read it instead",
                              engine=clone_engines.LABELS.get(options.engine, options.engine),
                              error=spoken.fallback_error)
        return await asyncio.to_thread(audio_tools.tempo, spoken.wav, options.speed)

    async def _test_worker(self, engine: str) -> Any:
        return self._cloned


def _engine_synthesizer(services: ChatMedia, opened: Opened) -> EngineSynthesizer:
    return EngineSynthesizer(services.tts, services.settings.paths.data_dir, opened.viewer.user_id,
                             stt=getattr(services, "stt", None))


SYNTHESIZER = _engine_synthesizer


# ----- who may do what ----------------------------------------------------------------------------------------------

def shared_state(database: Any, artifact_id: str) -> str:
    return Permissions(database).state(artifact_id, SHARED_PERMISSION)


def check_speaker(database: Any, opened: Opened) -> None:
    """RuntimeRefused unless the artifact declared speech and the viewer is its owner, or the owner allowed it for
    the people he shares it with."""
    require(opened, SPEECH)
    if not opened.viewer.is_owner and shared_state(database, opened.artifact_id) != PERMISSION_ALLOWED:
        raise RuntimeRefused(403, msg("The owner of the AppliCE has not allowed other people to generate audio"))


def max_chars(settings: Any, opened: Opened) -> int:
    if opened.viewer.admin and opened.viewer.is_owner:
        return OWNER_MAX_CHARS
    from engine.api.network_limits import DEFAULT_TTS_MAX_CHARS
    server = getattr(settings, "server", None)
    return max(1, min(OWNER_MAX_CHARS, int(getattr(server, "network_tts_max_chars", DEFAULT_TTS_MAX_CHARS))))


def _data_dir(services: ChatMedia) -> Path:
    return Path(services.settings.paths.data_dir)


def _engine_rows(synthesizer: Any) -> list[dict[str, Any]]:
    """The saved-voice engines and whether each can speak here (a backend without the notion: Chatterbox only)."""
    status = getattr(synthesizer, "engine_status", None)
    if status is not None:
        return status()
    installed = bool(synthesizer.cloning_available())
    return [clone_engines.row(clone_engines.CHATTERBOX, "" if installed else clone_engines.ENVIRONMENT)]


async def available(services: ChatMedia, opened: Opened, synthesizer: Any,
                    engines: list[dict[str, Any]] | None = None) -> list[catalogue.Voice]:
    installed = await asyncio.to_thread(synthesizer.kokoro_installed)
    if engines is None:
        engines = await asyncio.to_thread(_engine_rows, synthesizer) if opened.viewer.is_owner else []
    usable = tuple(row["id"] for row in engines if row["available"]) or (clone_engines.CHATTERBOX,)
    return await asyncio.to_thread(catalogue.catalog, services.settings.speech, _data_dir(services),
                                   opened.viewer.user_id, opened.viewer.is_owner, installed, None, usable)


async def voices(services: ChatMedia, opened: Opened) -> dict[str, Any]:
    require(opened, SPEECH)
    synthesizer = SYNTHESIZER(services, opened)
    owner = opened.viewer.is_owner
    engines = await asyncio.to_thread(_engine_rows, synthesizer) if owner else []
    found = await available(services, opened, synthesizer, engines)
    state = shared_state(services.database, opened.artifact_id)
    may_speak = owner or state == PERMISSION_ALLOWED
    cloning = owner and any(row["available"] for row in engines)
    return {"voices": [voice.public() for voice in found], "is_owner": owner, "can_speak": may_speak,
            "can_clone": bool(cloning), "clone_engines": engines, "shared": state,
            "max_chars": max_chars(services.settings, opened), "mp3": audio_tools.ffmpeg() is not None,
            "queue": _waiting()}


def _voice(found: list[catalogue.Voice], wanted: Any, opened: Opened) -> catalogue.Voice:
    text = str(wanted or "").strip()
    if text.startswith(catalogue.CLONED + ":") and not opened.viewer.is_owner:
        raise RuntimeRefused(403, msg("Only the owner of the AppliCE can use its saved voices"))
    voice = catalogue.find(found, text)
    if voice is None:
        raise RuntimeRefused(400, msg("Unknown voice: {voice}", voice=text[:60] or "-"))
    return voice


def _number(value: Any, fallback: float, bounds: tuple[float, float]) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return fallback
    return round(min(bounds[1], max(bounds[0], number)), 3) if number == number else fallback


def engine_of(params: dict[str, Any], voice: catalogue.Voice) -> str:
    """The saved voice's engine: the one asked (it must be available here), else the voice's own."""
    if voice.engine != catalogue.CLONED:
        return clone_engines.CHATTERBOX
    wanted = str(params.get("engine") or "").strip().lower()
    if not wanted:
        return voice.speaks_with or clone_engines.CHATTERBOX
    if wanted not in voice.engines:
        raise RuntimeRefused(400, msg("This voice engine is not available on this computer: {engine}",
                                      engine=wanted[:20]))
    return wanted


def options_of(params: dict[str, Any], voice: catalogue.Voice) -> Options:
    language = str(params.get("language") or (voice.language if voice.language != "multi" else "it"))[:5]
    return Options(_number(params.get("speed"), 1.0, SPEED), _number(params.get("pitch"), 1.0, PITCH),
                   _number(params.get("exaggeration"), 0.5, UNIT), _number(params.get("cfg"), 0.5, UNIT),
                   language.split("-")[0].lower() or "it", engine_of(params, voice))


def _spoken(text: str, language: str, cloned: bool = False, words: Any = None) -> list[tuple[str, float, bool]]:
    """The pieces to say (piece, pause after it, whether it ends its paragraph), each cleaned for reading (Markdown,
    emoji, links) and with the page's pronunciation list applied: a piece left empty is dropped, its pause and its
    paragraph end go to the piece before. A saved voice gets one sentence (at most CLONED_PIECE_CHARS) per piece: on
    the CPU Chatterbox speaks about 20 times slower than real time, and its worker allows each request a few
    minutes."""
    from engine.assistant.speech.text_to_speech import markdown_to_speech_text
    reader = page_words(words, language)
    found: list[list] = []
    for piece, pause, ends in audio_tools.marked_pieces(text, CLONED_PIECE_CHARS if cloned else 0):
        clean = markdown_to_speech_text(piece, language)
        clean = reader(clean) if reader and clean else clean
        if clean:
            found.append([clean, pause, ends])
        elif found:
            found[-1][1] = max(found[-1][1], pause)
            found[-1][2] = found[-1][2] or ends
    return [(piece, pause, ends) for piece, pause, ends in found]


def page_words(words: Any, language: str) -> Any:
    """The page's pronunciation list as one substitution (pronunciation_reader.compile_reader, the respelling every
    voice reads), None when it has nothing for this language. A wrong entry is left out, never refused."""
    if not isinstance(words, list) or not words:
        return None
    from engine.assistant.speech.pronunciation_entries import clean_entries
    from engine.assistant.speech.pronunciation_reader import PLAIN, compile_reader
    entries = clean_entries(words[:MAX_WORDS], regex_allowed=False, strict=False, limit=MAX_WORDS)
    return compile_reader((entries, []), (language or "")[:2].lower(), PLAIN) if entries else None


# ----- the queue and its jobs ---------------------------------------------------------------------------------------

@dataclass
class Job:
    id: str
    artifact_id: str
    viewer_key: str
    total: int
    status: str = QUEUED
    done: int = 0
    result: dict[str, Any] | None = None
    error: str = ""
    created: float = field(default_factory=time.monotonic)
    cancelled: bool = False

    def public(self) -> dict[str, Any]:
        ahead = sum(1 for job in JOBS.values() if job.status in (QUEUED, RUNNING) and job.created < self.created)
        return {"job_id": self.id, "status": self.status, "done": self.done, "total": self.total,
                "position": ahead if self.status == QUEUED else 0, "result": self.result, "error": self.error}


JOBS: dict[str, Job] = {}
_LOCKS: "weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Lock]" = weakref.WeakKeyDictionary()
_TASKS: set[asyncio.Task] = set()


def _lock() -> asyncio.Lock:
    """The one synthesis lock of this event loop (asyncio.Lock is fair: the jobs run in their order)."""
    loop = asyncio.get_running_loop()
    found = _LOCKS.get(loop)
    if found is None:
        found = _LOCKS[loop] = asyncio.Lock()
    return found


def _waiting() -> int:
    return sum(1 for job in JOBS.values() if job.status in (QUEUED, RUNNING))


def _forget_old() -> None:
    now = time.monotonic()
    for job_id in [key for key, job in JOBS.items() if job.status in (DONE, FAILED) and now - job.created > JOB_KEEP_S]:
        del JOBS[job_id]


def _redo(services: ChatMedia, opened: Opened, params: dict[str, Any]) -> tuple[bytes, str, list, int] | None:
    """(the base audio, its type, the paragraphs' spans, the one to say again) when the page asks for one paragraph."""
    if not params.get("base"):
        return None
    read = getattr(core(services), "read_asset", None)
    found = read(opened.artifact, str(params["base"])[:64]) if read else None
    if not found or not str(found[1]).startswith("audio/"):
        raise RuntimeRefused(404, msg("Unknown audio file"))
    try:
        spans = [[float(start), float(end)] for start, end in params.get("paragraphs") or []]
        index = int(params.get("paragraph"))
    except (TypeError, ValueError):
        spans, index = [], -1
    ordered = all(0 <= start < end for start, end in spans) and all(
        spans[at][1] <= spans[at + 1][0] for at in range(len(spans) - 1))
    if not ordered or not 0 <= index < len(spans) or len(spans) > 10_000:
        raise RuntimeRefused(400, msg("This paragraph cannot be said again: generate the whole text"))
    return found[0], str(found[1]), spans, index


async def speak(services: ChatMedia, opened: Opened, params: dict[str, Any], limiter: AskLimiter | None = None) -> dict:
    """A queued synthesis job (module doc): {job_id, status, done, total, position, result, error}."""
    check_speaker(services.database, opened)
    synthesizer = SYNTHESIZER(services, opened)
    voice = _voice(await available(services, opened, synthesizer), params.get("voice"), opened)
    text = str(params.get("text") or "")
    limit = max_chars(services.settings, opened)
    if len(text) > limit:
        raise RuntimeRefused(413, msg("The text is too long: at most {limit} characters", limit=limit))
    options = options_of(params, voice)
    redo = _redo(services, opened, params)
    parts = _spoken(text, options.language, voice.engine == catalogue.CLONED, params.get("pronunciation"))
    if not parts:
        raise RuntimeRefused(400, msg("There is no text to read"))
    wanted = str(params.get("format") or "wav").lower()
    fmt = "mp3" if wanted == "mp3" and audio_tools.ffmpeg() else "wav"
    _forget_old()
    mine = sum(1 for job in JOBS.values() if job.viewer_key == opened.viewer.key and job.status in (QUEUED, RUNNING))
    if _waiting() >= MAX_QUEUED or mine >= MAX_QUEUED_PER_VIEWER:
        raise RuntimeRefused(429, msg("Too many audio generations are waiting: try again when one is finished"))
    if not (limiter or SPEAK_LIMITER).take(opened.artifact_id, opened.viewer.key):
        raise RuntimeRefused(429, msg("Too many audio generations from this AppliCE: try again in a minute"))
    job = Job(new_id(), opened.artifact_id, opened.viewer.key, len(parts))
    JOBS[job.id] = job
    task = asyncio.get_running_loop().create_task(_run(job, services, opened, synthesizer, voice, options, parts, fmt,
                                                       len(text), redo))
    _TASKS.add(task)
    task.add_done_callback(_TASKS.discard)
    return job.public()


class _Cancelled(Exception):
    pass


async def _run(job: Job, services: ChatMedia, opened: Opened, synthesizer: Any, voice: catalogue.Voice, options: Options,
               parts: list[tuple[str, float, bool]], fmt: str, chars: int, redo: tuple | None = None) -> None:
    started = time.monotonic()
    try:
        async with _lock():
            if job.cancelled:                       # stopped while it waited: it never runs
                raise _Cancelled
            job.status = RUNNING
            wavs = []
            for piece, _, _ in parts:
                wavs.append(await synthesizer.speak(voice, piece, options))
                job.done += 1
                if job.cancelled:                   # stopped while it ran: after the piece being said
                    raise _Cancelled
        pauses = [pause for _, pause, _ in parts]
        wav = await asyncio.to_thread(audio_tools.join, wavs, pauses)
        paragraphs = audio_tools.spans(wavs, pauses, [ends for _, _, ends in parts])
        if redo:
            wav, paragraphs = await asyncio.to_thread(_spliced, wav, *redo)
        duration, _ = audio_tools.info(wav)
        shape = await asyncio.to_thread(audio_tools.peaks, wav)
        data, mime = wav, "audio/wav"
        if fmt == "mp3":
            encoded = await asyncio.to_thread(audio_tools.to_mp3, wav)
            data, mime, fmt = (encoded, "audio/mpeg", "mp3") if encoded else (wav, "audio/wav", "wav")
        from engine.storage import ai_mark          # the "AI-generated" mark: a network viewer's always (LC-1)
        data = await asyncio.to_thread(ai_mark.marked, data, fmt, services.settings, opened.viewer.admin)
        name = f"voice-{datetime.now().strftime('%Y%m%d-%H%M%S')}.{fmt}"
        stored = await asyncio.to_thread(core(services).add_asset, opened.artifact, name=name, data=data,
                                         content_type=mime, added_by=opened.viewer.author)
        job.result = {"asset_id": str(stored.get("id")), "url": str(stored.get("url") or ""), "name": name,
                      "format": fmt, "type": mime, "size": len(data), "duration": round(duration, 2), "peaks": shape,
                      "voice": voice.id, "chars": chars, "seconds": round(time.monotonic() - started, 2),
                      "created": utc_now_iso(), "paragraphs": paragraphs}
        if getattr(synthesizer, "notice", ""):
            job.result["notice"] = synthesizer.notice    # the engine asked failed: Chatterbox read (said in the page)
        job.status = DONE
    except _Cancelled:
        job.status, job.error = FAILED, msg("Cancelled")
    except RuntimeRefused as exc:
        job.status, job.error = FAILED, exc.message
    except Exception as exc:                        # a voice that cannot speak now: said to the page, never raised
        logger.warning("Artifact speech failed (%s): %s", voice.id, exc)
        job.status, job.error = FAILED, msg("The audio could not be generated: {error}", error=str(exc)[:300])


def _spliced(new: bytes, base: bytes, mime: str, spans: list, index: int) -> tuple[bytes, list[list[float]]]:
    """The base audio with paragraph `index` replaced by `new`, and the paragraphs' spans moved after it."""
    if mime == "audio/mpeg":
        base = audio_tools.convert(base, ".mp3", ["-ac", "1"], ".wav")
        if base is None:
            raise RuntimeRefused(503, msg("MP3 needs ffmpeg, which is not on this computer"))
    start, end = spans[index]
    wav, length = audio_tools.splice(base, start, end, new)
    shift = length - (end - start)
    moved = [span if at < index else [round(start, 3), round(start + length, 3)] if at == index
             else [round(span[0] + shift, 3), round(span[1] + shift, 3)] for at, span in enumerate(spans)]
    return wav, moved


def job(opened: Opened, job_id: str) -> dict[str, Any]:
    """A job of this viewer on this artifact (404 for anybody else's)."""
    require(opened, SPEECH)
    found = JOBS.get(str(job_id or "")[:64])
    if found is None or found.artifact_id != opened.artifact_id or found.viewer_key != opened.viewer.key:
        raise RuntimeRefused(404, msg("Unknown audio generation"))
    return found.public()


def cancel(opened: Opened, job_id: str) -> dict[str, Any]:
    """The viewer's own job stopped (module doc); a job that already ended is answered as it is."""
    require(opened, SPEECH)
    found = JOBS.get(str(job_id or "")[:64])
    if found is None or found.artifact_id != opened.artifact_id or found.viewer_key != opened.viewer.key:
        raise RuntimeRefused(404, msg("Unknown audio generation"))
    if found.status in (QUEUED, RUNNING):
        found.cancelled = True
        if found.status == QUEUED:                  # said at once; the task leaves the queue when its turn comes
            found.status, found.error = FAILED, msg("Cancelled")
    return found.public()


async def wait(job_id: str, timeout: float = 30.0) -> dict[str, Any]:
    """The job once it ended (tests and in-process callers)."""
    deadline = time.monotonic() + timeout
    while JOBS[job_id].status in (QUEUED, RUNNING) and time.monotonic() < deadline:
        await asyncio.sleep(0.01)
    return JOBS[job_id].public()


# ----- previews -------------------------------------------------------------------------------------------------------

PREVIEW_CACHE: "OrderedDict[tuple[str, str], dict[str, Any]]" = OrderedDict()


async def preview(services: ChatMedia, opened: Opened, wanted: Any, limiter: AskLimiter | None = None,
                  engine: Any = None) -> dict[str, Any]:
    """{voice, audio: a data: address of a WAV, duration}: the voice's preview sentence (a saved voice: with the
    engine asked, else its own)."""
    check_speaker(services.database, opened)
    synthesizer = SYNTHESIZER(services, opened)
    voice = _voice(await available(services, opened, synthesizer), wanted, opened)
    options = options_of({"engine": engine}, voice)
    key = (voice.id, opened.viewer.key if voice.engine == catalogue.CLONED else "", options.engine)
    cached = PREVIEW_CACHE.get(key)
    if cached is not None:
        PREVIEW_CACHE.move_to_end(key)
        return cached
    if not (limiter or PREVIEW_LIMITER).take(opened.artifact_id, opened.viewer.key):
        raise RuntimeRefused(429, msg("Too many audio generations from this AppliCE: try again in a minute"))
    try:
        async with _lock():
            wav = await synthesizer.speak(voice, voice.preview, options)
    except RuntimeRefused:
        raise
    except Exception as exc:
        logger.warning("Voice preview failed (%s): %s", voice.id, exc)
        raise RuntimeRefused(502, msg("The audio could not be generated: {error}", error=str(exc)[:300])) from exc
    duration, _ = audio_tools.info(wav)
    from engine.storage import ai_mark              # cached for every viewer: always marked (LC-1)
    wav = ai_mark.mark_bytes(wav, ".wav")
    answer = {"voice": voice.id, "audio": "data:audio/wav;base64," + base64.b64encode(wav).decode("ascii"),
              "duration": round(duration, 2)}
    PREVIEW_CACHE[key] = answer
    while len(PREVIEW_CACHE) > PREVIEW_CACHE_SIZE:
        PREVIEW_CACHE.popitem(last=False)
    return answer


# ----- the owner's saved voices --------------------------------------------------------------------------------------

def _voices_folder(services: ChatMedia, opened: Opened, name: str = "") -> Path:
    """Where the owner's voice `name` is (voice_store.py); without a name, where a new one goes."""
    from engine.assistant.speech.cloned_voice import saved_voices_folder
    return saved_voices_folder(_data_dir(services), opened.viewer.user_id, name)


async def clone(services: ChatMedia, opened: Opened, name: Any, consent: Any, sample_name: Any, content_type: Any,
                data: bytes, limiter: AskLimiter | None = None, engine: Any = None) -> dict[str, Any]:
    """A new saved voice from the sample (owner only, with consent): {voice, sample_seconds, consent_declared_at};
    `engine` (one on this computer; none = Qwen3-TTS when it is here, else the next one) is the one it speaks with."""
    from engine.tools.media.voices import voice_name

    require(opened, SPEECH)
    require_owner(opened)
    if consent is not True:
        raise RuntimeRefused(400, msg("A declaration of consent is needed: the voice must be yours or its owner must "
                                      "have agreed"))
    clean = voice_name(str(name or ""))
    if not clean:
        raise RuntimeRefused(400, msg("Give the voice a name (letters, digits, - and _)"))
    rows = await asyncio.to_thread(_engine_rows, SYNTHESIZER(services, opened))
    usable = tuple(row["id"] for row in rows if row["available"]) or (clone_engines.CHATTERBOX,)
    chosen = clone_engines.clean(engine, clone_engines.first_usable(usable))
    if chosen not in usable:
        raise RuntimeRefused(400, msg("This voice engine is not available on this computer: {engine}", engine=chosen))
    if not (limiter or CLONE_LIMITER).take(opened.artifact_id, opened.viewer.key):
        raise RuntimeRefused(429, msg("Too many voices made in a short time: try again later"))
    wav, seconds = await asyncio.to_thread(audio_tools.check_sample, sample_name, content_type, data)
    folder = _voices_folder(services, opened)
    folder.mkdir(parents=True, exist_ok=True)
    declared = utc_now_iso()
    (folder / f"{clean}.wav").write_bytes(wav)
    (folder / f"{clean}.json").write_text(json.dumps({
        "name": clean, "user_id": opened.viewer.user_id, "consent_declared_at": declared, "consent": CONSENT_TEXT,
        "source": f"artifact {opened.artifact_id}", "sample_seconds": seconds, "engine": chosen}), encoding="utf-8")
    for key in [key for key in PREVIEW_CACHE if key[0] == f"{catalogue.CLONED}:{clean}"]:
        PREVIEW_CACHE.pop(key, None)                # a replaced voice previews again
    voice = catalogue.find(catalogue.cloned_voices(_data_dir(services), opened.viewer.user_id, usable), clean)
    return {"voice": voice.public() if voice else {"id": f"{catalogue.CLONED}:{clean}", "name": clean},
            "sample_seconds": seconds, "consent_declared_at": declared}


def delete_voice(services: ChatMedia, opened: Opened, name: Any) -> dict[str, Any]:
    """The saved voice moved to <voices>/.trash/<time>/ (owner only); {name, deleted}."""
    from engine.tools.media.voices import voice_name

    require(opened, SPEECH)
    require_owner(opened)
    clean = voice_name(str(name or "").removeprefix(catalogue.CLONED + ":"))
    folder = _voices_folder(services, opened, clean)
    files = [path for path in (folder / f"{clean}.wav", folder / f"{clean}.json") if clean and path.is_file()]
    if not files:
        raise RuntimeRefused(404, msg("Unknown voice: {voice}", voice=clean or "-"))
    # the engines' files made from it (WhisperSpeech's embedding, Qwen3-TTS's clip and transcript) go with it
    files += [cache for cache in clone_engines.caches(folder / f"{clean}.wav") if cache.is_file()]
    trash = folder / ".trash" / datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    trash.mkdir(parents=True, exist_ok=True)
    for path in files:
        shutil.move(str(path), str(trash / path.name))
    for key in [key for key in PREVIEW_CACHE if key[0] == f"{catalogue.CLONED}:{clean}"]:
        PREVIEW_CACHE.pop(key, None)
    return {"name": clean, "deleted": True}


def decide_shared(database: Any, opened: Opened, allowed: bool) -> dict[str, str]:
    require(opened, SPEECH)
    require_owner(opened)
    state = Permissions(database).decide(opened.artifact_id, bool(allowed), opened.viewer.author, SHARED_PERMISSION)
    return {"capability": SHARED_PERMISSION, "state": state}


# ----- a generated file, to download -------------------------------------------------------------------------------

def audio(services: ChatMedia, opened: Opened, asset_id: str, fmt: str) -> tuple[bytes, str, str]:
    """(bytes, media type, file name) of an audio asset of the artifact, converted to wav / mp3 when asked."""
    require(opened, SPEECH)
    if fmt not in FORMATS:
        raise RuntimeRefused(400, msg("Unknown format: {format}", format=str(fmt)[:10]))
    read = getattr(core(services), "read_asset", None)
    found = read(opened.artifact, asset_id) if read else None
    if not found or not str(found[1]).startswith("audio/"):
        raise RuntimeRefused(404, msg("Unknown audio file"))
    data, mime, name = found
    stem = re.sub(r"[^\w.-]+", "_", Path(str(name or "audio")).stem)[:80] or "audio"
    if (fmt == "mp3") == (mime == "audio/mpeg"):
        return data, mime, f"{stem}.{fmt}"
    if fmt == "mp3":
        encoded = audio_tools.to_mp3(data)
        if encoded is None:
            raise RuntimeRefused(503, msg("MP3 needs ffmpeg, which is not on this computer"))
        return encoded, "audio/mpeg", f"{stem}.mp3"
    decoded = audio_tools.convert(data, ".mp3", ["-ac", "1"], ".wav")
    if decoded is None:
        raise RuntimeRefused(503, msg("MP3 needs ffmpeg, which is not on this computer"))
    return decoded, "audio/wav", f"{stem}.wav"
