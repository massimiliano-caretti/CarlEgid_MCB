"""
Talk mode on Telegram (integrations.telegram.voice_replies, engine/integrations/channels/telegram_voice.py): a voice
note question gets the text answer and then a voice note (sendVoice, OGG / Opus) with the AI-generated mark in the file
and an AI caption; /voice, /voice on, /voice off; the spoken part capped and said so; no text-to-speech, no mark or a
refused voice: the text alone and one log line; the switch off identical to today. The text-to-speech is a fake
(a short tone, no model); one test runs the real ffmpeg on the CPU for a fraction of a second. Nothing reaches
Telegram.
"""

from __future__ import annotations

import logging
import shutil
import subprocess

import numpy as np
import pytest

from engine.integrations.channels import telegram_voice
from engine.integrations.channels.telegram_voice import MAX_SPOKEN_CHARS, spoken_part
from engine.storage.ai_mark_formats import MARKER
from tests.support.telegram_fake import BotApi, paired_bridge, run
from tests.unit.integrations.test_sharing_bridge_batch import OWNER_TG, FakeRunner, _update

FAKE_OGG = b"OggS\x00fake-opus " + MARKER
REAL_ENCODED = telegram_voice.encoded


class FakeVoice:
    """The engine's text-to-speech stand-in: a 0.3 s tone, the texts it was asked to read kept."""

    def __init__(self):
        self.read: list[tuple[str, str | None]] = []

    def synthesize(self, text, voice_name=None, speed=1.0, pitch=1.0, phoneme_timings=False):
        from engine.assistant.artifacts.runtime.speech_audio import encode

        self.read.append((text, voice_name))
        rate = 16000
        return encode((0.2 * np.sin(np.linspace(0, 2 * np.pi * 220 * 0.3, int(rate * 0.3)))).astype(np.float32), rate)


@pytest.fixture
def voice(services, monkeypatch):
    fake = FakeVoice()
    monkeypatch.setattr(services, "tts", fake)
    monkeypatch.setattr(services.stt, "transcribe", lambda data, language=None: "how warm is it in the greenhouse?")
    monkeypatch.setattr(telegram_voice, "encoded", lambda wav: (FAKE_OGG, 2))
    return fake


def _voice_note(update_id: int) -> dict:
    return _update(update_id, OWNER_TG, voice={"file_id": "voice-1", "duration": 2})


def _form(content: bytes, name: str) -> str:
    """A field of a multipart upload."""
    head = f'name="{name}"'.encode()
    start = content.index(head) + len(head)
    return content[start:].split(b"\r\n\r\n", 1)[1].split(b"\r\n--", 1)[0].decode("utf-8")


# --------------------------------------------------------------------------- #
# What is read aloud
# --------------------------------------------------------------------------- #

def test_the_spoken_part_is_speakable_text_capped_at_a_sentence():
    text, cut = spoken_part("## Plan\n\n- **water** the [seedlings](https://example.org)", "en")
    assert (text, cut) == ("Plan water the seedlings", False)
    long = " ".join(f"Sentence number {i} is about the orchard." for i in range(200))
    text, cut = spoken_part(long, "en")
    assert cut and len(text) <= MAX_SPOKEN_CHARS and text.endswith("orchard.")


# --------------------------------------------------------------------------- #
# A voice note question
# --------------------------------------------------------------------------- #

def test_a_voice_note_question_gets_the_text_then_an_ai_marked_voice_note(services, voice):
    fake = BotApi()

    async def scenario():
        bridge = await paired_bridge(services, fake, FakeRunner(), voice_replies=True)
        await bridge.process_update(_voice_note(2))

    run(scenario())
    methods = [m for m in fake.methods() if m in ("sendMessage", "sendVoice")]
    assert methods == ["sendMessage", "sendVoice"]                 # the text first, always
    assert "4\\.5" in fake.of("sendMessage")[0]["text"]
    (method, content), = fake.uploads
    caption = _form(content, "caption")
    assert method == "sendVoice" and MARKER in content and b'filename="answer.ogg"' in content
    assert caption.startswith("🔊 AI-generated voice") and "first part" not in caption
    assert _form(content, "duration") == "2"
    assert voice.read and "4.5" in voice.read[0][0] and "**" not in voice.read[0][0]


def test_a_long_answer_reads_only_its_first_part_and_says_so(services, voice):
    fake = BotApi()
    long = " ".join(f"Row {i} of the seed list is ready." for i in range(300))
    runner = FakeRunner([{"type": "message_start"}, {"type": "token", "text": long}])

    async def scenario():
        bridge = await paired_bridge(services, fake, runner, voice_replies=True)
        await bridge.process_update(_voice_note(2))

    run(scenario())
    caption = _form(fake.uploads[-1][1], "caption")
    assert "It reads only the first part: the whole answer is in the text." in caption
    assert len(voice.read[0][0]) <= MAX_SPOKEN_CHARS
    assert len(fake.of("sendMessage")) >= 2                         # the whole answer as text, split


def test_a_written_question_gets_no_voice_note_unless_asked(services, voice):
    fake = BotApi()

    async def scenario():
        bridge = await paired_bridge(services, fake, FakeRunner(), voice_replies=True)
        await bridge.process_update(_update(2, OWNER_TG, "how warm is it?"))
        assert "sendVoice" not in fake.methods()
        await bridge.process_update(_update(3, OWNER_TG, "/voice on"))
        assert bridge.load_state().voice_always
        await bridge.process_update(_update(4, OWNER_TG, "and tomorrow?"))
        assert fake.methods().count("sendVoice") == 1
        await bridge.process_update(_update(5, OWNER_TG, "/voice off"))
        await bridge.process_update(_update(6, OWNER_TG, "and the day after?"))
        assert fake.methods().count("sendVoice") == 1
        chat = bridge.load_state().conversation_id                      # the runner is a fake: the chat by hand
        services.conversations.add_message(chat, "user", "and the day after?")
        services.conversations.add_message(chat, "assistant", "Mild, with a light breeze over the orchard.")
        await bridge.process_update(_update(7, OWNER_TG, "/voice"))      # the last answer read aloud
        return bridge

    bridge = run(scenario())
    assert fake.methods().count("sendVoice") == 2 and not bridge.load_state().voice_always
    assert voice.read[-1][0] == "Mild, with a light breeze over the orchard."
    texts = [body["text"] for body in fake.of("sendMessage")]
    assert "Every answer now comes also as a voice note." in texts
    assert "A voice note now comes only when you speak, or when you send /voice." in texts
    assert "/voice reads the last answer aloud" in bridge.help_text()


def test_voice_with_nothing_to_read_says_so(services, voice):
    fake = BotApi()

    async def scenario():
        bridge = await paired_bridge(services, fake, FakeRunner(), voice_replies=True)
        await bridge.process_update(_update(2, OWNER_TG, "/voice"))

    run(scenario())
    assert fake.of("sendMessage")[-1]["text"] == "No answer to read yet." and "sendVoice" not in fake.methods()


# --------------------------------------------------------------------------- #
# Fallbacks: the text alone, one log line
# --------------------------------------------------------------------------- #

def test_without_text_to_speech_the_text_goes_alone_with_one_log_line(services, voice, monkeypatch, caplog):
    monkeypatch.setattr(services, "tts", None)
    fake = BotApi()

    async def scenario():
        bridge = await paired_bridge(services, fake, FakeRunner(), voice_replies=True)
        with caplog.at_level(logging.WARNING, logger="engine.integrations.channels.telegram_voice"):
            await bridge.process_update(_voice_note(2))

    run(scenario())
    assert "sendVoice" not in fake.methods() and fake.methods().count("sendMessage") == 1
    lines = [r for r in caplog.records if r.name.endswith("telegram_voice")]
    assert len(lines) == 1 and "text only" in lines[0].getMessage()


def test_a_voice_note_that_cannot_be_marked_is_never_sent(services, voice, monkeypatch):
    from engine.assistant.artifacts.runtime import speech_audio

    monkeypatch.setattr(telegram_voice, "encoded", REAL_ENCODED)
    monkeypatch.setattr(speech_audio, "convert", lambda *args, **kwargs: b"not an ogg file at all")
    fake = BotApi()

    async def scenario():
        bridge = await paired_bridge(services, fake, FakeRunner(), voice_replies=True)
        await bridge.process_update(_voice_note(2))

    run(scenario())
    assert "sendVoice" not in fake.methods() and fake.methods().count("sendMessage") == 1


def test_a_refused_voice_keeps_the_text(services, voice):
    fake = BotApi()
    fake.refuse["sendVoice"] = (400, "Bad Request: VOICE_MESSAGES_FORBIDDEN")

    async def scenario():
        bridge = await paired_bridge(services, fake, FakeRunner(), voice_replies=True)
        await bridge.process_update(_voice_note(2))
        chat = bridge.load_state().conversation_id                      # the runner is a fake: the chat by hand
        services.conversations.add_message(chat, "user", "how warm is it?")
        services.conversations.add_message(chat, "assistant", "Warm enough for the seedlings.")
        await bridge.process_update(_update(3, OWNER_TG, "/voice"))

    run(scenario())
    texts = [body["text"] for body in fake.of("sendMessage")]
    assert texts[-1] == "The voice note could not be made on this computer." and "4\\.5" in texts[0]


# --------------------------------------------------------------------------- #
# The real conversion (ffmpeg on the CPU, a fraction of a second)
# --------------------------------------------------------------------------- #

def _has_libopus() -> bool:
    program = shutil.which("ffmpeg")
    if not program:
        return False
    found = subprocess.run([program, "-hide_banner", "-encoders"], capture_output=True, text=True, timeout=20)
    return "libopus" in found.stdout


@pytest.mark.skipif(not _has_libopus(), reason="ffmpeg with libopus is not installed")
def test_the_real_encoding_is_an_ogg_opus_voice_note_carrying_the_ai_mark():
    from engine.formats.audio.ogg import edit_comment_fields
    from engine.storage.ai_mark import add_ogg_writer

    add_ogg_writer(edit_comment_fields)                    # as the application does at start-up (engine/app/main.py)
    data, seconds = telegram_voice.encoded(FakeVoice().synthesize("hello"))
    assert data.startswith(b"OggS") and b"OpusHead" in data and MARKER in data and seconds == 1


# --------------------------------------------------------------------------- #
# The switch off: as today
# --------------------------------------------------------------------------- #

def test_switched_off_there_is_no_voice_and_no_voice_command(services, voice):
    fake = BotApi()
    runner = FakeRunner()

    async def scenario():
        bridge = await paired_bridge(services, fake, runner)
        await bridge.process_update(_voice_note(2))
        await bridge.process_update(_update(3, OWNER_TG, "/voice on"))
        return bridge

    bridge = run(scenario())
    assert "sendVoice" not in fake.methods() and not bridge.load_state().voice_always
    assert len(runner.requests) == 2                                 # "/voice on" is an ordinary message
    assert bridge.update_kinds() == ["message"] and "/voice" not in bridge.help_text()
    assert bridge._parts == {}                                       # nothing of the switch was even imported
