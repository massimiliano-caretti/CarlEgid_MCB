"""
HS5, the check with the person after a fall (engine/assistant/home_safety/voice_check.py, voice_words.py,
speaker.py), with a mocked voice, microphone and transcription:
  - the words: a cancel word stops, a help word (looked for first: "non sto bene") alarms, nothing / unclear asks
    again; the person's own words replace the defaults; the question in her voice's language;
  - the check: "sto bene" at the second attempt cancels the long lie and logs "cancelled" (no alarm); "aiuto" and no
    answer are alarms that reach the alert stub (nothing sent); a broken speaker is "unavailable", never an alarm;
    off, nothing runs; one check at a time; the transcription is never logged;
  - the speakers: the player per OS, a WAV through stdin or a temporary file deleted after.
"""

from __future__ import annotations

import asyncio
import os
import io
import json
import wave
from types import SimpleNamespace

import pytest

from engine.assistant.home_safety import monitor, speaker, voice_check, voice_words
from engine.assistant.home_safety.pose_session import PoseSession
from engine.core.settings.home_safety import HomeSafetySettings

OK, HELP, NONE, UNCLEAR = voice_words.OK, voice_words.HELP, voice_words.NONE, voice_words.UNCLEAR


# ---------------------------------------------------------------------------
# The words
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("text, language, expected", [
    ("Sì, sto bene, grazie.", "it", OK), ("Tutto a posto!", "it", OK), ("annulla", "it", OK),
    ("Aiuto!", "it", HELP), ("Non sto bene", "it", HELP), ("No.", "it", HELP), ("mi sono fatta male", "it", HELP),
    ("", "it", NONE), ("   ", "it", NONE), ("Sottotitoli a cura di...", "it", UNCLEAR),
    ("I'm fine", "en", OK), ("I am not fine", "en", HELP), ("Help me", "en", HELP), ("I can't get up", "en", HELP),
    ("Ça va", "fr", OK), ("Au secours", "fr", HELP), ("No estoy bien", "es", HELP), ("Mir geht es gut", "de", OK),
    ("Estou bem", "pt", OK), ("help", "xx", HELP),
])
def test_the_verdict_of_an_answer(text, language, expected):
    assert voice_words.verdict(text, language) == expected


def test_the_persons_own_words_replace_the_defaults_and_the_question_follows_the_voice():
    own = HomeSafetySettings(cancel_words=["girasole"], help_words=["arancia"])
    assert voice_words.verdict("girasole", "it", own) == OK and voice_words.verdict("sto bene", "it", own) == UNCLEAR
    assert voice_words.verdict("arancia", "it", own) == HELP
    assert voice_words.question("it").startswith("Tutto bene?") and voice_words.question("it_IT") == \
        voice_words.question("it")
    assert voice_words.question("ja") == voice_words.question("en")


# ---------------------------------------------------------------------------
# The check, with a mocked voice
# ---------------------------------------------------------------------------

class FakeVoice:
    def __init__(self, answers, language="it", fail=None):
        self.answers, self._language, self.fail = list(answers), language, fail
        self.said, self.listened = [], []

    def language(self):
        return self._language

    async def say(self, text):
        if self.fail:
            raise self.fail
        self.said.append(text)

    async def listen(self, seconds):
        self.listened.append(seconds)
        return voice_check.wav_of(b"\0\0" * 160)

    async def transcribe(self, wav, language):
        assert wav[:4] == b"RIFF" and language == self._language
        return self.answers.pop(0) if self.answers else ""


def services_for(tmp_path, **section):
    hs = HomeSafetySettings(**{"enabled": True, "sense_pose": True, "sense_long_lie": True, "voice_check": True,
                               **section})
    return SimpleNamespace(settings=SimpleNamespace(home_safety=hs, personality=SimpleNamespace(),
                                                    paths=SimpleNamespace(data_dir=tmp_path)))


def stream_for(services):
    session = PoseSession(services.settings.home_safety, "hall", 1.0)
    session.long_lie.start(1.0, "fall")
    return SimpleNamespace(key="camera:hall", name="hall", session=session)


def armed(services):
    monitor.forget()
    mon = monitor.monitor_for(services.settings.paths.data_dir)
    mon.arm(services.settings, True, "owner")
    return mon


def test_sto_bene_at_the_second_attempt_cancels_the_check_and_the_long_lie(tmp_path):
    services = services_for(tmp_path)
    mon, stream, voice = armed(services), stream_for(services), FakeVoice(["mmh", "sì sto bene"])
    outcome = asyncio.run(voice_check.after_fall(services, stream, {"decision": "suspicion"}, voice))
    assert outcome["reason"] == "cancelled" and outcome["attempts"] == 2 and len(voice.said) == 2
    assert voice.listened == [7.0, 7.0] and not stream.session.long_lie.active
    rows = mon.events(services.settings)
    assert rows[0]["decision"] == "voice_check" and rows[0]["reason"] == "cancelled"
    assert "sto bene" not in json.dumps(rows) and "mmh" not in json.dumps(rows)       # never the transcription
    monitor.forget()


@pytest.mark.parametrize("answers, kind, attempts", [(["aiuto!"], "voice_check.help", 1),
                                                     ([], "voice_check.no_answer", 2),
                                                     (["boh", "eh"], "voice_check.no_answer", 2)])
def test_help_or_no_answer_is_an_alarm_to_the_alert_stub(tmp_path, answers, kind, attempts):
    services = services_for(tmp_path)
    mon, stream = armed(services), stream_for(services)
    row = asyncio.run(voice_check.after_fall(services, stream, {}, FakeVoice(answers)))
    assert row["decision"] == "alarm" and row["signal"]["kind"] == kind and row["signal"]["attempts"] == attempts
    assert row["alert"] == "not_configured" and stream.session.long_lie.active        # nothing sent, timer goes on
    assert mon.events(services.settings)[0]["decision"] == "alarm"
    monitor.forget()


def test_a_broken_speaker_is_unavailable_never_an_alarm(tmp_path):
    services = services_for(tmp_path)
    mon = armed(services)
    voice = FakeVoice([], fail=speaker.SpeakerError("no audio player"))
    outcome = asyncio.run(voice_check.after_fall(services, stream_for(services), {}, voice))
    assert outcome["reason"] == "unavailable" and outcome["error"] == "SpeakerError"
    assert [row["decision"] for row in mon.events(services.settings)] == ["voice_check", "armed"]
    monitor.forget()


def test_off_nothing_runs_and_one_check_at_a_time(tmp_path):
    off = services_for(tmp_path, voice_check=False)
    armed(off)
    voice = FakeVoice(["aiuto"])
    assert asyncio.run(voice_check.after_fall(off, stream_for(off), {}, voice)) is None and voice.said == []
    services = services_for(tmp_path / "b")
    armed(services)
    voice_check._RUNNING.add("other")
    try:
        assert asyncio.run(voice_check.after_fall(services, stream_for(services), {}, voice)) is None
    finally:
        voice_check._RUNNING.discard("other")
    assert voice.said == []
    monitor.forget()


def test_the_needs_and_the_wav():
    needs = voice_check.needs(SimpleNamespace(home_safety=HomeSafetySettings(enabled=True, voice_check=True)))
    assert "home_safety.sense_pose" in needs
    with wave.open(io.BytesIO(voice_check.wav_of(b"\1\0" * 16000))) as found:
        assert (found.getnchannels(), found.getframerate(), found.getnframes()) == (1, 16000, 16000)


def test_the_real_voice_reads_the_language_of_her_default_voice():
    tts = SimpleNamespace(resolve_voice=lambda name: "paola", _voice_language=lambda name: "it")
    assert voice_check.Voice(SimpleNamespace(tts=tts)).language() == "it"
    assert voice_check.Voice(SimpleNamespace(tts=None)).language() == "it"


# ---------------------------------------------------------------------------
# The speakers
# ---------------------------------------------------------------------------

def test_the_player_of_each_os(monkeypatch):
    monkeypatch.setattr(speaker, "_ffmpeg", lambda: "/usr/bin/ffmpeg")
    linux = speaker.players("Linux")
    assert [args[-2:] for args, _ in linux] == [["pulse", "CarlEgid"], ["alsa", "default"]] and linux[0][1] is True
    assert speaker.players("Darwin")[0] == (["afplay", "{file}"], False)
    assert "SoundPlayer" in speaker.players("Windows")[0][0][-1]
    monkeypatch.setattr(speaker, "_ffmpeg", lambda: None)
    assert speaker.players("Linux") == []


def test_play_tries_the_players_in_order_and_deletes_its_temporary_file(monkeypatch, tmp_path):
    calls = []

    async def run(args, data):
        calls.append((args, data))
        return (1, "busy") if len(calls) == 1 else (0, "")

    monkeypatch.setattr(speaker, "_run", run)
    monkeypatch.setattr(speaker, "players", lambda: [(["first", "-i", "pipe:0"], True), (["second", "{file}"], False)])
    assert asyncio.run(speaker.play(b"RIFFwav")) == "second"
    assert calls[0][1] == b"RIFFwav" and calls[1][1] is None
    played = calls[1][0][1]
    assert played.endswith(".wav") and not os.path.exists(played)
    monkeypatch.setattr(speaker, "players", lambda: [])
    with pytest.raises(speaker.SpeakerError):
        asyncio.run(speaker.play(b"x"))
