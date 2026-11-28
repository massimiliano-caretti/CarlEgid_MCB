"""
Fast or accurate transcription: the question with per-file estimates, the user's words that skip it, the network /
unattended rule, the speech service loading the right model (local files only for the accurate one), the measured
real-time factor recorded and reused, and a two-turn ChatRunner conversation (request -> question; click -> transcript).
"""
from __future__ import annotations

import asyncio
import wave
from types import SimpleNamespace

import numpy as np
import pytest

from engine.assistant.speech import transcription_quality
from engine.assistant.speech.speech_to_text import ACCURATE, FAST

AUDIO_SECONDS = 180


class FakeStt:
    def __init__(self, accurate_present=True, fast_factor=0.25, accurate_factor=1.2):
        self.accurate_present = accurate_present
        self.factors = {FAST: fast_factor, ACCURATE: accurate_factor}
        self.calls: list[str] = []

    def model_name(self, quality=FAST):
        return "large-v3" if quality == ACCURATE else "small"

    def model_available(self, quality=FAST):
        return quality != ACCURATE or self.accurate_present

    def real_time_factor(self, quality=FAST):
        return self.factors[quality], False

    def transcribe(self, data, language=None, quality=FAST):
        self.calls.append(quality)
        return f"transcript ({quality})"

    def transcribe_segments(self, data, language=None, quality=FAST):
        self.calls.append(quality)
        return [(0.0, 1.5, "Good morning.")]


@pytest.fixture(autouse=True)
def fresh_questions():
    transcription_quality._asked.clear()
    yield
    transcription_quality._asked.clear()


@pytest.fixture
def audio(tmp_path):
    path = tmp_path / "talk.wav"
    with wave.open(str(path), "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(1)
        out.setframerate(8000)
        out.writeframes(b"\x80" * 8000 * AUDIO_SECONDS)
    return path


@pytest.fixture
def stt_services(services):
    services.stt = FakeStt()
    services.settings.speech.stt_ask_quality = True
    return services


def make_context(services, words="transcribe talk.wav", conversation_id="stt-chat", **fields):
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        return None

    context = ToolContext(conversation_id=conversation_id, model_name="m", services=services, emit=emit,
                          user_updates=lambda: [words], interactive=True)
    for name, value in fields.items():
        setattr(context, name, value)
    return context


def transcribe(context, path, **arguments):
    from engine.tools.media.generation import TranscribeAudioTool

    return asyncio.run(TranscribeAudioTool().run({"path": str(path), **arguments}, context))


# --------------------------------------------------------------------------- #
# The question
# --------------------------------------------------------------------------- #

def test_choice_offered_with_estimates_for_this_file(stt_services, audio):
    result = transcribe(make_context(stt_services), audio)
    assert result.end_turn and result.ok and stt_services.stt.calls == []          # nothing transcribed yet
    assert result.choices == ["Fast (small): ~1 min, good with clear audio",          # 180 s x 0.25
                              "Accurate (large-v3): ~4 min, better with noise and accents"]   # 180 s x 1.2
    assert "How should I transcribe talk.wav (3:00)?" in result.end_text
    assert all(choice in result.end_text for choice in result.choices)
    assert "NOT TRANSCRIBED YET" in result.output and "quality=" in result.output
    assert not list((make_context(stt_services).workspace / "outputs").glob("talk*"))


def test_the_question_reads_the_duration_off_the_event_loop(stt_services, audio, monkeypatch):
    """Review 2026-10-29: media_duration (ffprobe, up to 60 s) ran on the event loop in the tools' decide()."""
    import threading

    measured_in = []
    real = transcription_quality.media_duration
    monkeypatch.setattr(transcription_quality, "media_duration",
                        lambda path: measured_in.append(threading.get_ident()) or real(path))

    async def tool_turn():
        return threading.get_ident(), await transcription_quality.decide_async(make_context(stt_services), audio)

    loop_thread, decision = asyncio.run(tool_turn())
    assert decision.question is not None and "talk.wav (3:00)" in decision.question.end_text
    assert measured_in and loop_thread not in measured_in
    measured_in.clear()
    stated = asyncio.run(transcription_quality.decide_async(make_context(stt_services, "quick transcript"), audio))
    assert stated.quality == FAST and stated.question is None and measured_in == []     # no question: not measured


@pytest.mark.parametrize("words, quality", [
    ("trascrivi talk.wav, veloce", FAST), ("una trascrizione rapida per favore", FAST), ("quick transcript", FAST),
    ("trascrivi in modo preciso", ACCURATE), ("trascrizione perfetta di talk.wav", ACCURATE),
    ("the best transcript you can", ACCURATE), ("Precisa (large-v3): ~4 min, migliore con rumore e accenti", ACCURATE),
    ("Veloce (small): ~1 min, buona con audio chiaro", FAST), ("Schnell (small): ~1 Min.", FAST),
])
def test_stated_quality_skips_the_question(stt_services, audio, words, quality):
    result = transcribe(make_context(stt_services, words), audio, quality=FAST if quality == ACCURATE else ACCURATE)
    assert not result.end_turn and result.ok, result.output
    assert stt_services.stt.calls == [quality]              # the user's words win over the model's argument
    assert f"transcript ({quality})" in result.output


def test_ask_setting_off_uses_the_model_argument_or_fast(stt_services, audio):
    stt_services.settings.speech.stt_ask_quality = False
    assert not transcribe(make_context(stt_services), audio).end_turn
    transcribe(make_context(stt_services), audio, quality=ACCURATE)
    assert stt_services.stt.calls == [FAST, ACCURATE]


def test_off_calls_the_speech_engine_as_before(stt_services, audio):
    seen = []
    stt_services.stt = SimpleNamespace(transcribe=lambda data, language: seen.append(language) or "text",
                                       model_name=FakeStt().model_name, model_available=lambda q=FAST: True)
    stt_services.settings.speech.stt_ask_quality = False
    result = transcribe(make_context(stt_services), audio, language="en")
    assert result.ok and seen == ["en"]                     # the fast call keeps the plain two-argument signature


def test_only_the_fast_option_when_the_accurate_model_is_missing(stt_services, audio):
    stt_services.stt = FakeStt(accurate_present=False)
    result = transcribe(make_context(stt_services), audio)
    assert result.end_turn and result.choices == ["Fast (small): ~1 min, good with clear audio"]
    assert "The accurate model (large-v3) is not on this computer" in result.end_text
    stated = transcribe(make_context(stt_services, "trascrizione precisa", conversation_id="other"), audio)
    assert stt_services.stt.calls == [FAST] and "not on this computer" in stated.output


def test_network_users_and_unattended_turns_are_never_asked(stt_services, audio):
    network = transcribe(make_context(stt_services, restricted=True), audio)
    unattended = transcribe(make_context(stt_services, interactive=False, conversation_id="auto"), audio)
    sub_agent = transcribe(make_context(stt_services, agent_label="researcher", conversation_id="sub"), audio)
    assert not (network.end_turn or unattended.end_turn or sub_agent.end_turn)
    assert stt_services.stt.calls == [FAST, FAST, FAST]
    precise = transcribe(make_context(stt_services, "precise transcript", restricted=True), audio)
    assert precise.ok and stt_services.stt.calls[-1] == FAST                 # network users: always the light model


def test_typed_answer_after_the_question_trusts_the_model_reading(stt_services, audio):
    assert transcribe(make_context(stt_services), audio).end_turn
    result = transcribe(make_context(stt_services, "la seconda"), audio, quality=ACCURATE)
    assert not result.end_turn and stt_services.stt.calls == [ACCURATE]
    again = transcribe(make_context(stt_services, "now the other file"), audio)
    assert again.end_turn                                   # every new transcription asks again


def test_subtitles_transcribe_follows_the_same_rule(stt_services, audio):
    from engine.tools.media.subtitles import SubtitlesTool

    context = make_context(stt_services, "subtitles for talk.wav")
    asked = asyncio.run(SubtitlesTool().run({"action": "transcribe", "path": str(audio)}, context))
    assert asked.end_turn and len(asked.choices) == 2 and stt_services.stt.calls == []
    context = make_context(stt_services, "Accurate (large-v3): ~4 min, better with noise and accents")
    done = asyncio.run(SubtitlesTool().run({"action": "transcribe", "path": str(audio)}, context))
    assert done.ok and stt_services.stt.calls == [ACCURATE] and done.files[0].suffix == ".srt"


def test_question_is_localized_with_the_interface_catalog(stt_services, audio, monkeypatch):
    from engine.core import i18n

    catalog = {"Fast ({model}): ~{minutes} min, good with clear audio": "Veloce ({model}): ~{minutes} min, buona con audio chiaro",
               "How should I transcribe {name} ({duration})?": "Come trascrivo {name} ({duration})?"}
    monkeypatch.setattr(i18n, "_catalog", lambda code: catalog if code == "it" else {})
    result = transcribe(make_context(stt_services, language="it"), audio)
    assert result.choices[0] == "Veloce (small): ~1 min, buona con audio chiaro"
    assert result.choices[1].startswith("Accurate (large-v3)")      # not translated yet: English
    assert result.end_text.startswith("Come trascrivo talk.wav (3:00)?")


# --------------------------------------------------------------------------- #
# The speech service
# --------------------------------------------------------------------------- #

class FakeWhisper:
    created: list[tuple[str, dict]] = []

    def __init__(self, name, **kwargs):
        FakeWhisper.created.append((name, kwargs))
        self.name = name

    def transcribe(self, samples, **kwargs):
        return iter([SimpleNamespace(start=0.0, end=1.0, text=f" {self.name} ")]), None


def speech_service(monkeypatch, tmp_path, present=True, idle=0.0, **overrides):
    import faster_whisper

    from engine.core.settings import SpeechSettings
    from engine.assistant.speech import speech_to_text

    FakeWhisper.created = []
    monkeypatch.setattr(faster_whisper, "WhisperModel", FakeWhisper)
    monkeypatch.setattr(speech_to_text, "local_model_path", lambda name: "/models/x" if present else None)
    monkeypatch.setattr(speech_to_text, "decode_audio", lambda data: np.ones(16000 * 60, dtype=np.float32))
    settings = SpeechSettings(stt_accurate_idle_s=idle, **overrides)
    return speech_to_text.SpeechToText(settings, speed_file=tmp_path / "data" / "stt_speed.json")


def test_service_loads_the_right_model(monkeypatch, tmp_path):
    stt = speech_service(monkeypatch, tmp_path)
    assert stt.transcribe(b"x") == "small"
    assert stt.transcribe(b"x", quality=ACCURATE) == "large-v3"
    assert FakeWhisper.created[0] == ("small", {"device": "cpu", "compute_type": "int8", "local_files_only": True})
    assert FakeWhisper.created[1] == ("large-v3", {"device": "cpu", "compute_type": "int8", "local_files_only": True})
    assert stt._accurate is None and stt._model is not None          # idle 0: the large model is freed at once
    assert stt.transcribe_segments(b"x", quality=ACCURATE) == [(0.0, 1.0, "large-v3")]


def test_fast_model_falls_back_to_stt_model_and_one_large_model_at_most(monkeypatch, tmp_path):
    stt = speech_service(monkeypatch, tmp_path, stt_model="medium", stt_model_accurate="large-v3", idle=300)
    assert stt.model_name(FAST) == "medium"
    stt.transcribe(b"x")
    stt.transcribe(b"x", quality=ACCURATE)
    assert stt._model is None and stt._accurate is not None          # the large fast model made room
    stt.release_accurate()
    assert stt._accurate is None
    assert speech_service(monkeypatch, tmp_path, stt_model_fast="base").model_name(FAST) == "base"


def test_missing_accurate_model_is_never_downloaded(monkeypatch, tmp_path):
    stt = speech_service(monkeypatch, tmp_path, present=False)
    assert not stt.model_available(ACCURATE) and stt.model_available(FAST)
    with pytest.raises(RuntimeError, match="never downloaded"):
        stt.transcribe(b"x", quality=ACCURATE)
    assert FakeWhisper.created == []


def test_measured_factor_is_recorded_and_reused(monkeypatch, tmp_path, stt_services, audio):
    from engine.assistant.speech import speech_to_text

    stt = speech_service(monkeypatch, tmp_path)
    assert stt.real_time_factor(ACCURATE) == (1.2, False)            # conservative default before any run
    ticks = iter([100.0, 130.0])                                     # 60 s of audio in 30 s of work
    monkeypatch.setattr(speech_to_text, "time", SimpleNamespace(monotonic=lambda: next(ticks)))
    stt.transcribe(b"x", quality=ACCURATE)
    assert stt.real_time_factor(ACCURATE) == (0.5, True)
    assert stt.real_time_factor(FAST) == (0.25, False)
    stt.speed.record(stt.speed_key(ACCURATE), 5, 50)                 # a short clip is not a measurement
    assert stt.real_time_factor(ACCURATE) == (0.5, True)
    stt_services.stt = stt                                            # the next estimate uses it: 180 s x 0.5
    result = transcribe(make_context(stt_services), audio)
    assert result.choices[1] == "Accurate (large-v3): ~2 min, better with noise and accents"


def test_media_duration_from_the_wav_header(audio, tmp_path):
    assert transcription_quality.media_duration(audio) == AUDIO_SECONDS
    junk = tmp_path / "junk.bin"
    junk.write_bytes(b"not audio")
    assert transcription_quality.media_duration(junk) is None


# --------------------------------------------------------------------------- #
# Two turns through the ChatRunner
# --------------------------------------------------------------------------- #

def test_chat_turns_question_then_chosen_quality(stt_services, audio, tmp_path):
    from engine.agents.chat.runner import ChatTurnRequest
    from tests.unit.agents.strategy.test_requirements_attempts import drain
    from tests.unit.agents.chat.test_workflow_examples import MODEL, call, make_project, runner_with_small_model

    runner, fake, _ = runner_with_small_model(stt_services, make_project(tmp_path), enabled=False)
    stt_services.permissions.set_policy("transcribe_audio", "auto")

    async def select(*args, **kwargs):
        return [stt_services.tools.get("transcribe_audio")]

    stt_services.tool_selector.select = select

    async def scenario():
        conversation = stt_services.conversations.create_conversation(model=MODEL)
        fake.scripts = [call("transcribe_audio", path=str(audio), quality=FAST)]
        first = await drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation["id"], model=MODEL,
                                                               language="en", message=f"Transcribe {audio}")))
        await asyncio.gather(*runner._background, return_exceptions=True)
        options = next(a for m in stt_services.conversations.list_messages(conversation["id"])
                       for a in (m.get("attachments") or []) if a.get("kind") == "choices")["options"]
        fake.scripts = [call("transcribe_audio", path=str(audio), quality=ACCURATE),
                        {"message": {"content": "Here is the transcript."}, "done": True}]
        second = await drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation["id"], model=MODEL,
                                                                language="en", message=options[1])))
        await asyncio.gather(*runner._background, return_exceptions=True)
        return conversation, first, second, options

    conversation, first, second, options = asyncio.run(scenario())
    for events in (first, second):
        assert events[-1]["type"] == "done" and not [e for e in events if e["type"] == "error"]
    assert options[0].startswith("Fast (small): ~1 min") and options[1].startswith("Accurate (large-v3): ~4 min")
    assert stt_services.stt.calls == [ACCURATE]                       # turn 1 asked, turn 2 transcribed with large-v3
    messages = stt_services.conversations.list_messages(conversation["id"])
    question = next(m for m in messages if m["role"] == "assistant" and m["content"])
    assert question["content"].startswith("How should I transcribe talk.wav (3:00)?")
    assert messages.index(question) < next(i for i, m in enumerate(messages) if m["content"] == options[1])
    tools = [m for m in messages if m["role"] == "tool"]
    assert "NOT TRANSCRIBED YET" in tools[0]["content"] and "transcript (accurate)" in tools[1]["content"]
    assert any(a.get("name") == "talk_transcript.txt" for m in messages for a in (m.get("attachments") or []))
