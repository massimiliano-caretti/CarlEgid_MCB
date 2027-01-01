"""
The `speakers` tool and record mode with speakers, with the speech engine and the diarization engine mocked
(sherpa-onnx and pyannote are not installed here): transcribe -> files and names (enrolled voices applied, context
suggestions only listed), rename / export / anonymize, enroll / voices / forget_voice per user, the install hints when
nothing is installed (no work done), keyword-only selection (unrelated prompts byte-identical), today's transcription
calls unchanged, record mode off = unchanged, and a ChatRunner multi-turn (transcribe, then rename after the OK).
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import numpy as np
import pytest

from engine.assistant.speech.diarization import backends
from engine.assistant.speech.diarization.backends import Choice, Diarization
from engine.assistant.speech.diarization.voiceprints import VoiceprintStore

WORDS = [
    (0.0, 2.0, "Hello, my name is Anna.", [(0.0, 0.5, " Hello,"), (0.5, 0.8, " my"), (0.8, 1.2, " name"),
                                           (1.2, 1.4, " is"), (1.4, 2.0, " Anna.")]),
    (2.2, 4.0, "Welcome. Thank you, Marco.", [(2.2, 2.9, " Welcome."), (3.1, 3.5, " Thank"), (3.5, 3.7, " you,"),
                                              (3.7, 4.0, " Marco.")]),
]
TURNS = [(0.0, 3.0, 5), (3.0, 4.0, 2)]


class FakeStt:
    """Only the methods the tools call (no model_name: the quality question is not asked)."""

    def __init__(self):
        self.calls = []

    def transcribe_words(self, data, language=None, **options):
        self.calls.append(("words", language, options))
        return WORDS

    def transcribe_segments(self, data, language=None, **options):
        self.calls.append(("segments", language, options))
        return [(s, e, t) for s, e, t, _ in WORDS]


def mock_engine(monkeypatch, centroids=None, model="test-model"):
    calls = []
    monkeypatch.setattr(backends, "choose", lambda settings: Choice(backends.SHERPA, backends.SHERPA, "sherpa-onnx, offline, CPU"))

    def diarize(samples, settings, num_speakers=None, with_embeddings=False, choice=None):
        calls.append(num_speakers)
        return Diarization(backends.SHERPA, TURNS, centroids or {}, model if centroids else "")

    monkeypatch.setattr(backends, "diarize", diarize)
    monkeypatch.setattr("engine.assistant.speech.speech_to_text.decode_audio", lambda data: np.zeros(64000, dtype=np.float32))
    return calls


def make_context(services, user_id=None, conversation_id="spk"):
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        return None

    return ToolContext(conversation_id=conversation_id, model_name="m", services=services, emit=emit, user_id=user_id)


def run_tool(services, arguments, user_id=None):
    from engine.tools.media.speakers import SpeakersTool

    context = make_context(services, user_id)
    return asyncio.run(SpeakersTool().run(arguments, context)), context


@pytest.fixture
def media(tmp_path):
    path = tmp_path / "interview.mp3"
    path.write_bytes(b"\0" * 128)
    return path


# --------------------------------------------------------------------------- #
# transcribe
# --------------------------------------------------------------------------- #

def test_transcribe_writes_the_speaker_files_and_only_suggests_names(services, media, monkeypatch):
    calls = mock_engine(monkeypatch)
    services.stt = FakeStt()
    result, context = run_tool(services, {"action": "transcribe", "path": str(media), "num_speakers": 2,
                                          "formats": ["txt", "eaf", "rttm", "srt"], "language": "en"})
    assert result.ok, result.output
    assert calls == [2] and services.stt.calls == [("words", "en", {})]
    outputs = context.workspace / "outputs"
    assert sorted(p.name for p in result.files) == sorted(["interview_speakers.json", "interview_speakers.txt",
                                                          "interview_speakers.eaf", "interview_speakers.rttm",
                                                          "interview_speakers.srt"])
    assert all(p.parent == outputs for p in result.files)
    txt = (outputs / "interview_speakers.txt").read_text()
    assert txt == ("[00:00:00] Speaker 1: Hello, my name is Anna. Welcome.\n\n"
                   "[00:00:03] Speaker 2: Thank you, Marco.\n")
    assert "sherpa-onnx, offline, CPU" in result.output and "2 speakers" in result.output
    # the suggestions are in the result for the user, NOT applied
    assert "Speaker 1 may be Anna" in result.output and "NOT applied" in result.output
    data = json.loads((outputs / "interview_speakers.json").read_text())
    assert [s["name"] for s in data["speakers"]] == ["", ""] and data["suggestions"]
    # names said by the user are applied directly
    named, _ = run_tool(services, {"action": "transcribe", "path": str(media), "names": {"Speaker 2": "Marco"}})
    assert "Speaker 2 = Marco (named by the user)" in named.output
    assert named.files[0].name == "interview_speakers_2.json"            # never replaces the first transcript


def test_enrolled_voices_name_their_speakers_per_user(services, media, monkeypatch):
    anna, marco = np.array([1.0, 0.0, 0.0]), np.array([0.0, 1.0, 0.0])
    mock_engine(monkeypatch, centroids={5: anna * 0.9 + 0.05, 2: marco}, model="test-model")
    store = VoiceprintStore(services.settings.paths.data_dir / "voiceprints")
    store.enroll("u" * 32, "Anna", "test-model", anna, 12.0)
    services.stt = FakeStt()
    mine, _ = run_tool(services, {"action": "transcribe", "path": str(media)}, user_id="u" * 32)
    assert "Named by enrolled voices" in mine.output and "Speaker 1 = Anna" in mine.output
    data = json.loads(mine.files[0].read_text())
    assert data["speakers"][0]["name"] == "Anna" and data["speakers"][0]["name_source"] == "voice"
    # another user does not get the first user's voices
    other, _ = run_tool(services, {"action": "transcribe", "path": str(media)}, user_id="v" * 32)
    assert "Named by enrolled voices" not in other.output


def test_nothing_installed_returns_the_commands_and_does_no_work(services, media):
    from engine.domains.framework import dependencies

    dependencies.clear_cache()
    services.stt = FakeStt()
    result, context = run_tool(services, {"action": "transcribe", "path": str(media)})
    assert not result.ok and "sherpa-onnx is not installed" in result.output and "pip install sherpa-onnx" in result.output
    assert services.stt.calls == [] and not list((context.workspace / "outputs").iterdir())
    enroll, _ = run_tool(services, {"action": "enroll", "path": str(media), "name": "Anna"})
    assert not enroll.ok and "embedding model" in enroll.output
    services.settings.speech.diarization_backend = "off"
    off, _ = run_tool(services, {"action": "transcribe", "path": str(media)})
    assert not off.ok and "turned off" in off.output


# --------------------------------------------------------------------------- #
# rename / export / anonymize
# --------------------------------------------------------------------------- #

def first_transcript(services, media, monkeypatch):
    mock_engine(monkeypatch)
    services.stt = FakeStt()
    result, context = run_tool(services, {"action": "transcribe", "path": str(media)})
    return result.files[0], context


def test_rename_export_anonymize(services, media, monkeypatch):
    source, context = first_transcript(services, media, monkeypatch)
    original = source.read_text()
    renamed, _ = run_tool(services, {"action": "rename", "path": str(source),
                                     "names": {"Speaker 1": "Anna", "Speaker 2": "Marco"}, "formats": ["md", "vtt"]})
    assert renamed.ok and [p.name for p in renamed.files] == ["interview_named_speakers.json",
                                                             "interview_named_speakers.md", "interview_named_speakers.vtt"]
    assert "<v Marco>Thank you, Marco." in renamed.files[2].read_text()
    bad, _ = run_tool(services, {"action": "rename", "path": str(source), "names": {"Speaker 7": "X"}})
    assert not bad.ok and "Speaker 1" in bad.output
    assert not run_tool(services, {"action": "rename", "path": str(source)})[0].ok
    exported, _ = run_tool(services, {"action": "export", "path": str(renamed.files[0]),
                                      "formats": ["textgrid", "qdpx", "iramuteq", "docx"]})
    assert exported.ok and {p.suffix for p in exported.files} == {".TextGrid", ".qdpx", ".txt", ".docx"}
    anonymous, _ = run_tool(services, {"action": "anonymize", "path": str(renamed.files[0]), "formats": ["txt"]})
    assert anonymous.ok
    text = next(p for p in anonymous.files if p.name.endswith("_speakers.txt")).read_text()
    assert "Anna" not in text and "Marco" not in text and "Person A" in text
    key = anonymous.files[-1]
    assert key.name == "interview_named_pseudonyms_map.json"
    assert json.loads(key.read_text()) == {"Anna": "Person A", "Marco": "Person B"}
    assert source.read_text() == original                       # inputs never changed
    not_ours = media.with_suffix(".json")
    not_ours.write_text("{}")
    assert "not a CarlEgid speaker transcript" in run_tool(services, {"action": "export", "path": str(not_ours)})[0].output


# --------------------------------------------------------------------------- #
# Voices: enroll / list / forget (confirmed), per user
# --------------------------------------------------------------------------- #

def test_enroll_list_and_forget_with_confirmation(services, media, monkeypatch):
    from engine.tools.media.speakers import SpeakersTool

    class Embedder:
        model_id = "test-model"

        def embed(self, samples):
            return np.array([0.1, 0.2, 0.3])

    monkeypatch.setattr(backends, "embedder_for", lambda settings: Embedder())
    monkeypatch.setattr("engine.assistant.speech.speech_to_text.decode_audio", lambda data: np.zeros(16000 * 12, dtype=np.float32))
    enrolled, _ = run_tool(services, {"action": "enroll", "path": str(media), "name": "Anna"}, user_id="u" * 32)
    assert enrolled.ok and "Anna enrolled" in enrolled.output and "12 s" in enrolled.output
    again, _ = run_tool(services, {"action": "enroll", "path": str(media), "name": "Anna"}, user_id="u" * 32)
    assert not again.ok and "replace" in again.output
    assert "Anna" in run_tool(services, {"action": "voices"}, user_id="u" * 32)[0].output
    assert "No voice enrolled" in run_tool(services, {"action": "voices"}, user_id="v" * 32)[0].output
    assert not run_tool(services, {"action": "forget_voice", "name": "Anna"}, user_id="v" * 32)[0].ok
    tool = SpeakersTool()
    context = make_context(services, "u" * 32)
    assert tool.requires_confirmation({"action": "forget_voice", "name": "Anna"}, context)
    assert not tool.requires_confirmation({"action": "transcribe", "path": "x"}, context)
    assert tool.target_paths({"action": "voices", "path": "/etc/passwd"}, context) == []
    assert run_tool(services, {"action": "forget_voice", "name": "Anna"}, user_id="u" * 32)[0].ok
    # too short a sample
    monkeypatch.setattr("engine.assistant.speech.speech_to_text.decode_audio", lambda data: np.zeros(16000, dtype=np.float32))
    short, _ = run_tool(services, {"action": "enroll", "path": str(media), "name": "Bob"})
    assert not short.ok and "too short" in short.output


def test_registered_keyword_only_with_a_policy(services):
    from engine.agents.tool_choice.tool_selector import KEYWORD_ONLY_TOOLS

    assert services.tools.get("speakers") is not None and "speakers" in KEYWORD_ONLY_TOOLS
    assert services.permissions.policy_for("speakers") == "auto"
    assert services.settings.speech.record_speakers is False and services.settings.speech.diarization_backend == "auto"


# --------------------------------------------------------------------------- #
# Selection: keyword only, unrelated prompts byte-identical
# --------------------------------------------------------------------------- #

class SameVector:
    async def embed(self, model, texts):
        return [[1.0, 0.0, 0.0] for _ in texts]


def selected(registry, text, conversation_id=None):
    from engine.agents.tool_choice.tool_selector import ToolSelector

    selector = ToolSelector(registry, SameVector(), "embed-model")
    return asyncio.run(selector.select(text, computer_access=True, conversation_id=conversation_id))


@pytest.mark.parametrize("text", ["transcribe this recording", "trascrivi questa registrazione", "my bluetooth speaker is broken",
                                  "make subtitles for this video", "scrivi una poesia sul mare", "parla più forte",
                                  "who is the speaker of the house?"])
def test_unrelated_turns_send_byte_identical_tools(text):
    from engine.tools.framework.registry import ToolRegistry, default_tools

    with_tool = selected(ToolRegistry(), text, "c1")
    without = selected(ToolRegistry([t for t in default_tools() if t.name != "speakers"]), text, "c1")
    assert "speakers" not in [t.name for t in with_tool]
    assert json.dumps([t.schema() for t in with_tool]) == json.dumps([t.schema() for t in without])


@pytest.mark.parametrize("text", ["trascrivi l'intervista con chi parla", "transcribe the interview with speaker labels",
                                  "who said what in this meeting?", "diarization of interview.mp3", "diarizzazione",
                                  "export it as ELAN .eaf", "make an RTTM file", "Praat TextGrid please",
                                  "corpus IRaMuTeQ per interlocutore", "export to REFI-QDA", "speaker 1 is the interviewer",
                                  "registra la mia impronta vocale", "qui parle dans cet enregistrement",
                                  "quién habla en la entrevista", "wer spricht hier"])
def test_speaker_requests_get_the_tool(text):
    from engine.tools.framework.registry import ToolRegistry

    assert "speakers" in [t.name for t in selected(ToolRegistry(), text)]


# --------------------------------------------------------------------------- #
# Today's transcription calls are unchanged
# --------------------------------------------------------------------------- #

def test_plain_transcription_calls_ask_no_word_times(monkeypatch):
    from engine.core.settings import SpeechSettings
    from engine.assistant.speech import speech_to_text

    seen = []

    class Model:
        def transcribe(self, samples, **kwargs):
            seen.append(kwargs)
            words = [SimpleNamespace(start=0.0, end=0.4, word=" Hi"), SimpleNamespace(start=0.4, end=1.0, word=" there")]
            return iter([SimpleNamespace(start=0.0, end=1.0, text=" Hi there ", words=words)]), None

    stt = speech_to_text.SpeechToText(SpeechSettings())
    monkeypatch.setattr(stt, "_load_model", lambda: Model())
    monkeypatch.setattr(speech_to_text, "decode_audio", lambda data: np.ones(10, dtype=np.float32))
    assert stt.transcribe(b"x") == "Hi there" and stt.transcribe_segments(b"x") == [(0.0, 1.0, "Hi there")]
    expected = {"language": None, "vad_filter": True, "beam_size": 5}
    assert seen == [expected, expected]                         # byte-identical to the calls before diarization
    assert stt.transcribe_words(b"x") == [(0.0, 1.0, "Hi there", [(0.0, 0.4, " Hi"), (0.4, 1.0, " there")])]
    assert seen[-1] == {**expected, "word_timestamps": True}


# --------------------------------------------------------------------------- #
# Record mode
# --------------------------------------------------------------------------- #

class RecordStt:
    def __init__(self):
        self.calls = []

    def model_name(self, quality="fast"):
        return "small"

    def model_available(self, quality="fast"):
        return quality == "fast"

    def transcribe(self, data, language=None, quality="fast"):
        self.calls.append(("text", data))
        return data.decode()

    def transcribe_words(self, data, language=None, quality="fast"):
        self.calls.append(("words", data))
        return [(0.0, 2.0, data.decode(), [(0.0, 1.0, " " + data.decode().split()[0]),
                                           (1.0, 2.0, " " + data.decode().split()[1])])]


def record_services(tmp_path, record_speakers):
    from engine.llm.catalogue.model_queue import ModelQueue
    from tests.unit.assistant.speech.test_record_record_mode import FakeOllama, notes_stores

    settings = SimpleNamespace(
        speech=SimpleNamespace(record_chunk_s=30, record_max_minutes=10, record_accurate_pass=True,
                               record_speakers=record_speakers),
        memory=SimpleNamespace(summary_model="summary-model"), server=SimpleNamespace(model_queue_max_wait_s=900),
        paths=SimpleNamespace(data_dir=tmp_path, workspace_dir=tmp_path / "workspace"))
    return SimpleNamespace(settings=settings, stt=RecordStt(), ollama=FakeOllama(), **notes_stores(tmp_path),
                           residency=SimpleNamespace(turn_active=False), scheduler=None,
                           model_queue=ModelQueue(enabled=lambda: False))


async def record_two_chunks(services):
    from engine.assistant.speech.recording import DONE, RecordingService
    from tests.unit.assistant.speech.test_record_record_mode import wait_for_state

    service = RecordingService(services, busy_recheck_s=0.02)
    recording = service.start("c" * 32, "u" * 32, "en")
    service.add_chunk(recording, 0, b"hello there", "audio/webm")
    service.add_chunk(recording, 1, b"good morning", "audio/webm")
    await asyncio.sleep(0.1)
    service.finish(service.store.get(recording["id"]), "English")
    done = await wait_for_state(service, recording["id"], {DONE, "error"})
    return service, done


@pytest.mark.asyncio
async def test_record_mode_off_is_unchanged(tmp_path, monkeypatch):
    from engine.assistant.speech.recording import NOTES_QUESTION

    def never(*args, **kwargs):
        raise AssertionError("diarization must not run with record_speakers off")

    monkeypatch.setattr(backends, "choose", never)
    services = record_services(tmp_path, record_speakers=False)
    service, done = await record_two_chunks(services)
    assert done["state"] == "done" and [kind for kind, _ in services.stt.calls] == ["text", "text"]
    assert all("segments" not in chunk for chunk in done["chunks"]) and "speakers" not in done
    transcript = service.store.transcript_path(done).read_text()
    assert transcript == "## 00:00:00\n\nhello there\n\n## 00:00:30\n\ngood morning"
    assert any(NOTES_QUESTION.splitlines()[0] in prompt for prompt in services.ollama.prompts)


@pytest.mark.asyncio
async def test_record_mode_with_speakers(tmp_path, monkeypatch):
    from engine.assistant.speech.recording import NOTES_QUESTION_SPEAKERS, public

    monkeypatch.setattr(backends, "choose", lambda settings: Choice(backends.SHERPA, "", "sherpa-onnx, offline, CPU"))
    seen = {}

    def diarize(samples, settings, num_speakers=None, with_embeddings=False, choice=None):
        seen["seconds"] = samples.size / 16000
        # chunk 0 lasts 2 s: "hello" speaker 0, "there" speaker 1; chunk 1 (from 2 s): speaker 1 then 0
        return Diarization(backends.SHERPA, [(0.0, 1.0, 0), (1.0, 3.0, 1), (3.0, 4.0, 0)])

    monkeypatch.setattr(backends, "diarize", diarize)
    monkeypatch.setattr("engine.assistant.speech.speech_to_text.decode_audio", lambda data: np.zeros(32000, dtype=np.float32))
    services = record_services(tmp_path, record_speakers=True)
    service, done = await record_two_chunks(services)
    assert done["state"] == "done", done
    assert [kind for kind, _ in services.stt.calls] == ["words", "words"] and seen["seconds"] == 4.0
    assert done["chunks"][0]["text"] == "hello there"                  # the live transcript text is the same
    transcript = service.store.transcript_path(done).read_text()
    assert transcript == ("## 00:00:00\n\n**Speaker 1** [00:00:00]: hello\n\n**Speaker 2** [00:00:01]: there\n\n"
                          "## 00:00:02\n\n**Speaker 2** [00:00:02]: good\n\n**Speaker 1** [00:00:03]: morning")
    assert any(NOTES_QUESTION_SPEAKERS.splitlines()[0] in prompt for prompt in services.ollama.prompts)
    assert [s["label"] for s in done["speakers"]] == ["Speaker 1", "Speaker 2"]
    copy = tmp_path / "workspace" / ("c" * 32) / "outputs"
    [json_file] = list(copy.glob("recording_*_speakers.json"))
    assert json.loads(json_file.read_text())["format"] == "carlegid-speakers"
    assert service.store.speakers_path(done).is_file()
    assert "speakers_file" not in public(done) and public(done)["speakers"] == done["speakers"]


@pytest.mark.asyncio
async def test_record_mode_speakers_not_installed_still_writes_the_notes(tmp_path, monkeypatch):
    from engine.assistant.speech.recording import NOTES_QUESTION

    def unavailable(settings):
        raise backends.DiarizationUnavailable("sherpa-onnx is not installed: ...")

    monkeypatch.setattr(backends, "choose", unavailable)
    services = record_services(tmp_path, record_speakers=True)
    service, done = await record_two_chunks(services)
    assert done["state"] == "done" and done["artifact_id"]
    assert "sherpa-onnx is not installed" in done["speakers_error"]
    assert service.store.transcript_path(done).read_text().startswith("## 00:00:00\n\nhello there")
    assert any(NOTES_QUESTION.splitlines()[0] in prompt for prompt in services.ollama.prompts)


# --------------------------------------------------------------------------- #
# Multi-turn through the ChatRunner: transcribe, then the user confirms a suggested name
# --------------------------------------------------------------------------- #

def test_chat_turns_transcribe_then_rename_after_the_ok(services, media, monkeypatch, tmp_path):
    from engine.agents.chat.runner import ChatTurnRequest
    from tests.unit.agents.strategy.test_requirements_attempts import drain
    from tests.unit.agents.chat.test_workflow_examples import MODEL, call, make_project, runner_with_small_model

    mock_engine(monkeypatch)
    services.stt = FakeStt()
    runner, fake, _ = runner_with_small_model(services, make_project(tmp_path), enabled=False)

    async def select(*args, **kwargs):
        return [services.tools.get("speakers")]

    services.tool_selector.select = select

    async def scenario():
        conversation = services.conversations.create_conversation(model=MODEL)
        fake.scripts = [call("speakers", action="transcribe", path=str(media)),
                        {"message": {"content": "Two speakers. Is Speaker 1 Anna?"}, "done": True}]
        first = await drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation["id"], model=MODEL,
                                                               language="en", message="Who speaks in interview.mp3?")))
        await asyncio.gather(*runner._background, return_exceptions=True)
        written = next(a for m in services.conversations.list_messages(conversation["id"])
                       for a in (m.get("attachments") or []) if a.get("name") == "interview_speakers.json")
        fake.scripts = [call("speakers", action="rename", path=written["path"], names={"Speaker 1": "Anna"}),
                        {"message": {"content": "Renamed."}, "done": True}]
        second = await drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation["id"], model=MODEL,
                                                                language="en", message="Yes, Speaker 1 is Anna")))
        await asyncio.gather(*runner._background, return_exceptions=True)
        return conversation, first, second

    conversation, first, second = asyncio.run(scenario())
    for events in (first, second):
        assert events[-1]["type"] == "done" and not [e for e in events if e["type"] == "error"]
    tool_messages = [m for m in services.conversations.list_messages(conversation["id"]) if m["role"] == "tool"]
    assert "Speaker 1 may be Anna" in tool_messages[0]["content"]
    assert "Speaker 1 = Anna (named by the user)" in tool_messages[1]["content"]
