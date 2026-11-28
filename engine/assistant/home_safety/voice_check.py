"""
The check with the person after a fall (HS5): she asks aloud "Tutto bene?" on this computer's speakers (her local
voice, speech/text_to_speech.py), listens home_safety.check_listen_s through the microphone and transcribes the
answer locally (speech/speech_to_text.py), up to home_safety.check_attempts times.

  a cancel word ("sto bene", "annulla"...)   the check stops, the long lie of this incident too (logged "cancelled")
  a help word ("aiuto"...)                   a "voice_check" / "voice_check.help" signal: an alarm alone (model.py)
  no answer, or only unclear words           a "voice_check" / "voice_check.no_answer" signal: an alarm alone
  no voice, speaker, microphone or STT       logged "unavailable": no alarm from the check, the long lie still runs

The alarm goes to the alert stub (alerts.py: nothing leaves the computer until the owner chooses the contacts and
the photo yes / no, HS12 / HS15). The audio stays in memory and the transcription is read once and dropped: only the
verdict and the attempts are logged. One check at a time in the process; only a FALL starts one, and never inside
the quiet of the aggression path (HS6 distress phrase / gesture, HS8 interaction: Monitor.may_speak() false, the
check logged "silenced"). Needs home_safety.voice_check, and home_safety.sense_pose (falls start it).
"""

from __future__ import annotations

import asyncio
import io
import logging
import time
import wave
from typing import Any

from engine.assistant.home_safety import monitor, voice_words
from engine.assistant.home_safety.signals import Signal, switched_on
from engine.core.service_views import MediaBackends

logger = logging.getLogger(__name__)

SOURCE = "voice_check"
LISTEN_RATE = 16000
_RUNNING: set[str] = set()


def needs(settings: Any) -> list[str]:
    from engine.formats.audio.decode import find_ffmpeg

    found = [] if switched_on(monitor.section(settings), "pose") else ["home_safety.sense_pose"]
    return found + ([] if find_ffmpeg() else ["ffmpeg"])


def wav_of(pcm: bytes, rate: int = LISTEN_RATE) -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(rate)
        out.writeframes(pcm)
    return buffer.getvalue()


# ---------------------------------------------------------------------------
# The voice, the ears (replaced in the tests)
# ---------------------------------------------------------------------------

class Voice:
    def __init__(self, services: MediaBackends):
        self.services = services

    def language(self) -> str:
        tts = getattr(self.services, "tts", None)
        try:
            return str(tts._voice_language(tts.resolve_voice(None)) or "it")
        except Exception:                                 # no voice installed: the phrase in Italian, the default
            return "it"

    async def say(self, text: str) -> None:
        from engine.assistant.home_safety import speaker

        wav = await asyncio.to_thread(self.services.tts.synthesize, text)
        await speaker.play(wav)

    async def listen(self, seconds: float) -> bytes:
        from engine.assistant.speech import microphone

        return wav_of(await microphone.capture(seconds), microphone.RATE)

    async def transcribe(self, wav: bytes, language: str) -> str:
        return await asyncio.to_thread(self.services.stt.transcribe, wav, language)


# ---------------------------------------------------------------------------
# The check
# ---------------------------------------------------------------------------

async def ask(voice: Any, settings: Any) -> tuple[str, int]:
    """(verdict OK | HELP | NONE | UNCLEAR, the attempts made)."""
    language = voice.language()
    attempts = max(1, int(getattr(settings, "check_attempts", 2) or 1))
    listen_s = max(2.0, float(getattr(settings, "check_listen_s", 7.0) or 7.0))
    found = voice_words.NONE
    for attempt in range(1, attempts + 1):
        await voice.say(voice_words.question(language))
        heard = await voice.transcribe(await voice.listen(listen_s), language)
        found = voice_words.verdict(heard, language, settings)
        del heard                                         # never kept
        if found in (voice_words.OK, voice_words.HELP):
            return found, attempt
    return found, attempts


async def after_fall(services: MediaBackends, stream: Any, row: dict, voice: Any = None) -> dict | None:
    """The check for one counted fall; the logged outcome (None: off, or a check already running)."""
    settings = services.settings
    hs = monitor.section(settings)
    if not monitor.enabled(settings) or not switched_on(hs, SOURCE) or _RUNNING:
        return None
    key = getattr(stream, "key", "")
    mon = monitor.monitor_for(settings.paths.data_dir)
    camera = getattr(stream, "name", "")
    if not mon.may_speak():                           # the aggression path (HS6, HS8): never a word aloud
        note = {"decision": SOURCE, "reason": "silenced", "camera": camera}
        await asyncio.to_thread(mon.note, settings, note)
        return note
    _RUNNING.add(key)
    try:
        try:
            found, attempts = await ask(voice or Voice(services), hs)
        except asyncio.CancelledError:
            raise
        except Exception as exc:                          # no voice / speaker / microphone / STT now
            logger.warning("Home safety: the voice check could not run: %s", exc)
            note = {"decision": SOURCE, "reason": "unavailable", "error": type(exc).__name__, "camera": camera}
            await asyncio.to_thread(mon.note, settings, note)
            return note
        if found == voice_words.OK:
            stream.session.cancel()
            note = {"decision": SOURCE, "reason": "cancelled", "attempts": attempts, "camera": camera}
            await asyncio.to_thread(mon.note, settings, note)
            return note
        kind = "help" if found == voice_words.HELP else "no_answer"
        signal = Signal(SOURCE, f"{SOURCE}.{kind}", 1.0 if kind == "help" else 0.9, time.time(),
                        labels={"camera": camera, "attempts": attempts, "verdict": found})
        rows = await asyncio.to_thread(mon.observe, settings, [signal])
        return rows[0] if rows else None
    finally:
        _RUNNING.discard(key)


__all__ = ["SOURCE", "Voice", "after_fall", "ask", "needs", "wav_of"]
