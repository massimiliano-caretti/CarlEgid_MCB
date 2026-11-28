"""
Fast or accurate? The quality of a FILE transcription (transcribe_audio, subtitles transcribe, understand_video).

Two faster-whisper models (engine/assistant/speech/speech_to_text.py): a fast one (small) and an accurate one (large-v3, local
files only). The user's own words in this turn decide (engine/tools/browser_tools.turn_user_texts): "veloce / rapida /
fast / quick" -> fast, "precisa / accurata / perfetta / accurate / best" -> accurate, or the label of the button they
clicked (it names the model, "(small)" / "(large-v3)", in every language). When their words say nothing and
speech.stt_ask_quality is on, the tool does not transcribe yet: decide() returns a question that ends the turn, with one
button per model and an estimate for THIS file (its duration x the model's real-time factor measured on this machine,
or a conservative default before the first measurement). The click continues the conversation; the next call reads the
quality from the click (or, after a typed answer such as "the second one", from the model's `quality` argument, which is
trusted only once the question was asked in this chat).

Nobody is asked when nobody can answer (automations, scheduled tasks, remote channels, sub-agents, direct tool calls:
ToolContext.interactive) or when the user is connected from the network: the fast model, unless an unattended request
says "accurate". Voice input (microphone, voice notes of the channels) never comes here: it is conversation, always fast.
"""

from __future__ import annotations

import asyncio
import logging
import re
import subprocess
import time
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from engine.core.platform import os_support
from engine.core.i18n import localized, msg
from engine.assistant.speech.speech_to_text import ACCURATE, FAST, QUALITIES
from engine.tools.framework.base import ToolContext, ToolResult

logger = logging.getLogger(__name__)

QUALITY_PARAMETER = {
    "type": "string", "enum": list(QUALITIES),
    "description": "fast (small model) or accurate (large model, slower): only when the user chose it",
}

FAST_WORDS = ("veloce", "veloci", "velocemente", "rapida", "rapido", "rapidamente", "fast", "faster", "quick",
              "quickly")
# never "perfetto" / "best": "Perfetto, grazie!" and "best regards" are no request for the large model (2026-10-29)
ACCURATE_WORDS = ("precisa", "preciso", "precisione", "accurata", "accurato", "perfetta", "accurate",
                  "accurately", "precise", "the best quality", "best transcript", "best possible", "the best you can",
                  "massima qualità", "alta qualità", "high quality")
ASKED_TTL_SECONDS = 6 * 3600          # a question asked in a chat is still "the question" for this long

_asked: dict[str, float] = {}         # conversation id -> when the quality question was asked


@dataclass
class QualityDecision:
    quality: str = FAST
    question: ToolResult | None = None      # not None: return it, nothing is transcribed in this turn
    note: str = ""                          # for the tool result (e.g. why the accurate model was not used)


def _word_pattern(words: tuple[str, ...]) -> re.Pattern:
    return re.compile(r"(?<!\w)(" + "|".join(re.escape(word) for word in words) + r")(?!\w)", re.IGNORECASE)


FAST_PATTERN = _word_pattern(FAST_WORDS)
ACCURATE_PATTERN = _word_pattern(ACCURATE_WORDS)


def stated_quality(texts: list[str], fast_model: str, accurate_model: str) -> str | None:
    """The quality the user's words ask for, None when they say nothing (or both)."""
    text = "\n".join(texts)
    lowered = text.lower()
    fast_label = bool(fast_model) and f"({fast_model.lower()})" in lowered
    accurate_label = bool(accurate_model) and f"({accurate_model.lower()})" in lowered
    if fast_label != accurate_label:                          # a clicked button names its model
        return FAST if fast_label else ACCURATE
    fast, accurate = bool(FAST_PATTERN.search(text)), bool(ACCURATE_PATTERN.search(text))
    if fast != accurate:
        return FAST if fast else ACCURATE
    return None


def media_duration(path: Path) -> float | None:
    """Seconds of audio: the WAV header, else ffprobe; None when unknown."""
    try:
        with wave.open(str(path), "rb") as audio:
            if audio.getframerate() > 0:
                return audio.getnframes() / float(audio.getframerate())
    except (wave.Error, EOFError, OSError):
        pass
    try:
        result = subprocess.run([os_support.program("ffprobe"), "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0",
                                 str(path)], capture_output=True, text=True, timeout=60, check=False)
        value = float(result.stdout.strip().splitlines()[-1])
        return value if value > 0 else None
    except (OSError, subprocess.SubprocessError, ValueError, IndexError):
        return None


def estimate_minutes(stt, quality: str, seconds: float | None) -> int | None:
    if not seconds:
        return None
    factor, _measured = stt.real_time_factor(quality)
    return max(1, round(seconds * factor / 60))


def _clock(seconds: float) -> str:
    seconds = int(round(seconds))
    hours, rest = divmod(seconds, 3600)
    return f"{hours}:{rest // 60:02d}:{rest % 60:02d}" if hours else f"{rest // 60}:{rest % 60:02d}"


def option_label(stt, quality: str, seconds: float | None):
    model = stt.model_name(quality)
    minutes = estimate_minutes(stt, quality, seconds)
    if quality == ACCURATE:
        if minutes is None:
            return msg("Accurate ({model}): better with noise and accents", model=model)
        return msg("Accurate ({model}): ~{minutes} min, better with noise and accents", model=model, minutes=minutes)
    if minutes is None:
        return msg("Fast ({model}): good with clear audio", model=model)
    return msg("Fast ({model}): ~{minutes} min, good with clear audio", model=model, minutes=minutes)


def _settings(context: ToolContext):
    return getattr(getattr(getattr(context, "services", None), "settings", None), "speech", None)


def _user_texts(context: ToolContext) -> list[str]:
    from engine.tools.web.browser import turn_user_texts

    try:
        return turn_user_texts(context)
    except Exception as exc:                                   # a context without a conversation (direct calls)
        logger.debug("User texts of the turn not read: %s", exc)
        return []


def _accurate_usable(stt) -> bool:
    try:
        return bool(stt.model_available(ACCURATE))
    except Exception as exc:
        logger.info("Accurate speech model not checked: %s", exc)
        return False


def _missing_note(stt) -> str:
    return (f"the accurate model ({stt.model_name(ACCURATE) or 'none configured'}) is not on this computer "
            "(it is never downloaded): fast model used")


def decide(context: ToolContext, path: Path, requested: str | None = None,
           ask: Callable[..., ToolResult | None] | None = None) -> QualityDecision:
    """The quality of this transcription, or the question to ask first (see the module docstring). ask: builds the
    question (quality_question by default; decide_async defers it)."""
    speech = _settings(context)
    stt = getattr(getattr(context, "services", None), "stt", None)
    if speech is None or stt is None or not hasattr(stt, "model_name"):
        return QualityDecision(FAST)                          # a bare engine (tests, tools called directly)
    requested = requested if requested in QUALITIES else None
    conversation = str(getattr(context, "conversation_id", "") or "")
    stated = stated_quality(_user_texts(context), stt.model_name(FAST), stt.model_name(ACCURATE))
    if getattr(context, "restricted", False):
        return QualityDecision(FAST)                          # network users: the light model, never a question
    accurate_ok = _accurate_usable(stt)
    interactive = bool(getattr(context, "interactive", False)) and getattr(context, "agent_label", None) is None
    asked_at = _asked.get(conversation)
    asked_before = asked_at is not None and time.monotonic() - asked_at < ASKED_TTL_SECONDS
    if stated is not None:
        quality = stated
    elif not interactive:
        quality = FAST                                        # nobody to ask: the fast model
    elif not speech.stt_ask_quality or asked_before:
        quality = requested or FAST                           # the model's reading of the answer / of the request
    else:
        _asked[conversation] = time.monotonic()
        return QualityDecision(question=(ask or quality_question)(context, stt, path, accurate_ok))
    _asked.pop(conversation, None)
    if quality == ACCURATE and not accurate_ok:
        return QualityDecision(FAST, note=_missing_note(stt))
    return QualityDecision(quality)


async def decide_async(context: ToolContext, path: Path, requested: str | None = None) -> QualityDecision:
    """decide() for the tools: the duration in the question (ffprobe, a subprocess of up to 60 s) is read in a worker
    thread instead of on the event loop, and only when the question is asked (review 2026-10-29)."""
    asked: list[tuple] = []
    decision = decide(context, path, requested, ask=lambda *args: asked.append(args))
    if not asked:
        return decision
    seconds = await asyncio.to_thread(media_duration, path)
    return QualityDecision(question=quality_question(*asked[0], seconds=seconds))


_MEASURE = object()


def quality_question(context: ToolContext, stt, path: Path, accurate_ok: bool, seconds=_MEASURE) -> ToolResult:
    """The question that ends the turn: one button per usable model, each with its estimate for this file (seconds:
    the media duration when already read)."""
    language = getattr(context, "language", "") or ""
    seconds = media_duration(path) if seconds is _MEASURE else seconds
    options = [option_label(stt, FAST, seconds)]
    if accurate_ok:
        options.append(option_label(stt, ACCURATE, seconds))
    if seconds:
        question = msg("How should I transcribe {name} ({duration})?", name=path.name, duration=_clock(seconds))
    else:
        question = msg("How should I transcribe {name}?", name=path.name)
    lines = [localized(question, language), ""] + [f"- {localized(option, language)}" for option in options]
    if not accurate_ok:
        lines += ["", localized(msg("The accurate model ({model}) is not on this computer, so only the fast one is "
                                    "offered (CarlEgid never downloads it by itself).",
                                    model=stt.model_name(ACCURATE) or "-"), language)]
    end_text = "\n".join(lines)
    output = ("NOT TRANSCRIBED YET: the user is asked to choose the quality (fast or accurate) of the transcription of "
              f"{path} and sees the options as buttons. Do not call any other tool now. When they answer, call the "
              "same tool again on the same file with quality='fast' or quality='accurate' as they chose."
              + ("" if accurate_ok else " Only the fast model is installed."))
    return ToolResult(output, choices=[localized(option, language) for option in options], end_turn=True,
                      end_text=end_text)


def transcribe_kwargs(quality: str) -> dict:
    """Arguments for SpeechToText.transcribe / transcribe_segments: the fast call stays the plain call."""
    return {"quality": quality} if quality == ACCURATE else {}


def status_text(path: Path, stt, quality: str):
    if quality == ACCURATE:
        return msg("Transcribing {name} with the accurate model ({model})", name=path.name,
                   model=stt.model_name(ACCURATE))
    return msg("Transcribing {name}", name=path.name)
