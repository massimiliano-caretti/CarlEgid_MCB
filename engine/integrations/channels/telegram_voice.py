"""
Talk mode on Telegram (integrations.telegram.voice_replies, off by default): an answer also comes back as a voice note.

When
  The owner's message was a voice note, or he asked for it: /voice reads the last answer of the chat aloud, /voice on
  sends every answer also as a voice note, /voice off goes back to "only when I speak" (kept in the bridge state).

How
  - The text answer is ALWAYS sent first, as without the switch (accessibility; the voice note never replaces it).
  - CarlEgid's own local text-to-speech (services.tts, the voice AppliCE's and the audio summary's engine), under the
    engine's one synthesis lock (engine/assistant/artifacts/runtime/speech.py). ONE neutral voice: the Piper voice of
    the answer's language when one is configured, else the default voice; never a saved (cloned) voice, no names.
  - The spoken part is capped at MAX_SPOKEN_CHARS (cut at a sentence); the caption then says that only the first part
    is read and the whole answer is in the text.
  - OGG encoded with Opus (ffmpeg, mono, 32 kb/s): the format Telegram shows as a voice message (sendVoice, up to
    50 MB and a caption of 0-1024 characters).
  - The AI-generated mark is ALWAYS written into the file (engine/storage/ai_mark.py, the owner's "maximum disclaimers":
    channels always marked, whatever media.ai_mark says), and the caption says it is an AI voice. A file that cannot be
    marked is not sent.
  - No text-to-speech, no ffmpeg, a failed synthesis, conversion or mark, or Telegram refusing the voice: the text
    alone, and one log line.
"""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from typing import Any

from engine.core.i18n import msg

logger = logging.getLogger(__name__)

MAX_SPOKEN_CHARS = 1500                           # about a minute and a half of speech
OPUS_ARGUMENTS = ["-ac", "1", "-c:a", "libopus", "-b:a", "32k", "-application", "voip"]
MAX_VOICE_BYTES = 50 * 1024 * 1024                # sendVoice limit of the Bot API


class NotSpoken(Exception):
    """The voice note was not made; the message says why (logged once, the text was sent)."""


def spoken_part(answer: str, language: str | None) -> tuple[str, bool]:
    """(the text to read, whether it was cut): Markdown made speakable, at most MAX_SPOKEN_CHARS, cut at a sentence."""
    from engine.assistant.speech.text_to_speech import markdown_to_speech_text

    text = markdown_to_speech_text(answer or "", language)
    if len(text) <= MAX_SPOKEN_CHARS:
        return text, False
    cut = max(text.rfind(mark, 0, MAX_SPOKEN_CHARS) for mark in (". ", "! ", "? ", "; "))
    cut = cut + 1 if cut > MAX_SPOKEN_CHARS // 2 else text.rfind(" ", 0, MAX_SPOKEN_CHARS)
    return text[:cut if cut > 0 else MAX_SPOKEN_CHARS].strip(), True


def narrator_voice(settings: Any, language: str) -> str | None:
    """The configured Piper voice that speaks `language` (the default one first), else the default voice (None)."""
    speech = getattr(settings, "speech", None)
    configured = dict(getattr(speech, "tts_voices", {}) or {})
    default = str(getattr(speech, "tts_default_voice", "") or "") or None
    spoken = {name: Path(str(path)).name[:2].lower() for name, path in configured.items()}
    if default in spoken and spoken[default] == language:
        return default
    for name, code in spoken.items():
        if code == language and Path(str(configured[name])).expanduser().is_file():
            return name
    return default


def encoded(wav: bytes) -> tuple[bytes, int]:
    """(the OGG / Opus voice note with the AI-generated mark, its seconds); NotSpoken when either step fails."""
    from engine.assistant.artifacts.runtime.speech_audio import convert, info
    from engine.storage import ai_mark
    from engine.storage.ai_mark_formats import MARKER

    ogg = convert(wav, ".wav", OPUS_ARGUMENTS, ".ogg")
    if not ogg:
        raise NotSpoken("no OGG / Opus from ffmpeg (missing, or without libopus)")
    marked = ai_mark.mark_bytes(ogg, ".ogg")          # always: a channel's media are always marked (owner, 2A)
    if MARKER not in marked:
        raise NotSpoken("the AI-generated mark could not be written into the voice note")
    if len(marked) > MAX_VOICE_BYTES:
        raise NotSpoken("the voice note is over the 50 MB of sendVoice")
    return marked, max(1, int(round(info(wav)[0])))


class TelegramVoice:
    def __init__(self, bridge: Any):
        self._bridge = bridge

    def wanted(self, inbound: Any) -> bool:
        """The owner spoke (a voice note or an audio file), or asked for every answer by voice (/voice on)."""
        return any(file.is_audio for file in inbound.files) or bool(self._bridge.load_state().voice_always)

    async def _wav(self, text: str, language: str) -> bytes:
        from engine.assistant.artifacts.runtime import speech

        services = self._bridge._services
        tts = getattr(services, "tts", None)
        if tts is None:
            raise NotSpoken("text-to-speech is not available on this computer")
        voice = narrator_voice(getattr(services, "settings", None), language)
        async with speech._lock():                     # the engine's one synthesis at a time
            return await asyncio.to_thread(tts.synthesize, text, voice)

    async def reply(self, address: Any, answer: str, language: str | None = None) -> bool:
        """The answer (already sent as text) as a voice note; False with one log line when it could not be made."""
        from engine.assistant.language.voice_words import language_of

        api = getattr(self._bridge, "_api", None)
        spoken_language = language_of(answer) or (language or "")[:2] or "en"
        text, cut = spoken_part(answer, spoken_language)
        if api is None or not text.strip():
            return False
        caption = self._bridge.say(msg("🔊 AI-generated voice (CarlEgid's text-to-speech): the answer is also in the text."),
                                   language)
        if cut:
            caption += "\n" + self._bridge.say(msg("It reads only the first part: the whole answer is in the text."),
                                               language)
        try:
            wav = await self._wav(text, spoken_language)
            data, seconds = await asyncio.to_thread(encoded, wav)
            await api.send_voice(address, data, caption, seconds)
        except Exception as exc:
            logger.warning("Telegram voice reply not sent, text only: %s: %s", type(exc).__name__, str(exc)[:200])
            return False
        return True

    async def command(self, text: str, state: Any, address: Any) -> None:
        """/voice (the last answer read aloud), /voice on, /voice off."""
        bridge = self._bridge
        argument = (text.split()[1] if len(text.split()) > 1 else "").lower()
        if argument in ("on", "off"):
            state.voice_always = argument == "on"
            bridge.save_state(state)
            await bridge.send(address, msg("Every answer now comes also as a voice note.") if state.voice_always
                              else msg("A voice note now comes only when you speak, or when you send /voice."))
            return
        conversation_id = state.conversation_id
        _, answer, _ = bridge._last_exchange(conversation_id) if conversation_id else ("", "", [])
        if conversation_id and bridge._confidential(conversation_id):
            from engine.security.privacy.sensitive import withheld_notice

            await bridge.send(address, withheld_notice())
            return
        if not answer:
            await bridge.send(address, msg("No answer to read yet."))
            return
        if not await self.reply(address, answer, state.language or None):
            await bridge.send(address, msg("The voice note could not be made on this computer."))
