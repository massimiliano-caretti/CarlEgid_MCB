"""
Argus inside CarlEgid and outside it (all mocked: a scripted Ollama, a fake speech recogniser, no network):

  - the agent declaration valid and built in, not owner only, its five tools keyword-gated main-loop tools (IT and
    EN requests offer them, near-misses with "manipolazione dei dati" / "data manipulation" do not);
  - the tools on CarlEgid's services: an analysis saved per user with its Markdown copy, read back by id and listed,
    a text file read, a network user's turn served (the persons' chats of every account), the model of the chat used;
  - analyze_audio: Whisper's timed words, the delivery measures (a louder, higher word is an emphasis marker), timed
    quotes;
  - mcp-serve offers the tools when named; the standalone MCP server (official SDK, in process): its tools, a call,
    the saved-analysis resources, a file outside its roots refused;
  - personality.argus_reading: off = nothing, on = one "reading.argus" event; its exams_features line.
"""

from __future__ import annotations

import asyncio
import re
import wave
from pathlib import Path

import numpy as np
import pytest

from engine.domains.humanities.argus import prosody
from tests.unit.domains.humanities.argus.stubs import FakeOllama, Script

TEXT = ("These reckless traitors want to destroy our country. Experts say the crisis is everywhere. "
        "Only we can save it, and we must act now before it is too late.")


# --------------------------------------------------------------------------- #
# Declaration and keyword gate
# --------------------------------------------------------------------------- #

def test_declaration_valid_and_built_in():
    from engine.domains.framework import registry
    from engine.domains.humanities.argus.agent import AGENT

    assert "engine.domains.humanities.argus.agent" in registry.BUILTIN_MODULES
    assert registry.validate(AGENT) == [] and registry.get("argus") is AGENT
    assert not AGENT.owner_only and AGENT.playbook
    names = {factory.name for factory in AGENT.main_tools}
    assert names == {"argus_analyze_text", "argus_analyze_audio", "argus_compare_sources",
                     "argus_extract_techniques", "argus_report"}
    assert set(AGENT.auto_tools) == names and names <= set(AGENT.tools)


@pytest.mark.parametrize("request_text", [
    "analizza con Argus questo comizio", "quali tecniche di manipolazione usa questo articolo?",
    "is this speech manipulative?", "find the logical fallacies in this op-ed", "c'è propaganda in questo post?",
    "fammi un'analisi critica del discorso di questo editoriale", "is there emotional manipulation here?",
    "questo è benaltrismo?", "spot the dog whistles in this ad"])
def test_main_keywords_offer_argus(request_text):
    from engine.domains.humanities.argus.agent import AGENT

    assert re.search(AGENT.main_keywords, request_text.lower())


@pytest.mark.parametrize("request_text", [
    "la manipolazione dei dati in pandas è lenta", "data manipulation with numpy", "frame the photo better",
    "analizza questo file csv", "write a persuasive cover letter", "the argument of this function is wrong"])
def test_near_misses_do_not_offer_argus(request_text):
    from engine.domains.humanities.argus.agent import AGENT

    assert not re.search(AGENT.main_keywords, request_text.lower())


# --------------------------------------------------------------------------- #
# The tools on CarlEgid's services
# --------------------------------------------------------------------------- #

def _context(services, restricted=False, user_id=None, language="en"):
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        return None

    conversation = services.conversations.create_conversation(model="chat-model")["id"]
    return ToolContext(conversation_id=conversation, model_name="chat-model", services=services, emit=emit,
                       restricted=restricted, user_id=user_id, language=language)


def _run(tool_class, arguments, context):
    return asyncio.run(tool_class().run(arguments, context))


def test_analyze_text_saves_per_user_and_reads_back(services, monkeypatch):
    from engine.domains.humanities.argus import main_tools as tools

    fake = FakeOllama(Script())
    monkeypatch.setattr(services, "ollama", fake)
    context = _context(services, user_id="user-1")
    result = _run(tools.ArgusAnalyzeTextTool, {"text": TEXT, "title": "Rally"}, context)
    assert result.ok and "Overall Manipulation Score" in result.output
    assert set(fake.models) == {"chat-model"}                         # the chat's model
    analysis_id = re.search(r"Argus analysis (\S+) saved", result.output).group(1)
    assert result.files and result.files[0].read_text(encoding="utf-8").startswith("# Rally")
    saved = Path(services.settings.paths.data_dir) / "argus" / "user-1" / f"{analysis_id}.json"
    assert saved.is_file()
    listed = _run(tools.ArgusReportTool, {}, context)
    assert analysis_id in listed.output
    as_json = _run(tools.ArgusReportTool, {"id": analysis_id, "format": "json"}, context)
    assert '"overall_manipulation_score"' in as_json.output
    other = _run(tools.ArgusReportTool, {}, _context(services, user_id="user-2"))
    assert analysis_id not in other.output                             # another user's analyses stay apart


def test_text_file_and_network_user(services, monkeypatch):
    from engine.domains.humanities.argus import main_tools as tools

    monkeypatch.setattr(services, "ollama", FakeOllama(Script()))
    context = _context(services, restricted=True, user_id="friend")      # a person's chat of another account
    path = context.workspace / "outputs" / "speech.txt"
    path.write_text(TEXT, encoding="utf-8")
    result = _run(tools.ArgusTechniquesTool, {"path": str(path)}, context)
    assert result.ok and '"techniques"' in result.output
    lexical = _run(tools.ArgusAnalyzeTextTool, {"text": TEXT, "depth": "lexical"}, context)
    assert lexical.ok and "depth lexical" in lexical.output
    assert _run(tools.ArgusAnalyzeTextTool, {}, context).ok is False


def test_compare_tool(services, monkeypatch):
    from engine.domains.humanities.argus import main_tools as tools

    monkeypatch.setattr(services, "ollama", FakeOllama(Script()))
    result = _run(tools.ArgusCompareTool, {"sources": [{"title": "A", "text": TEXT},
                                                        {"title": "B", "text": "The council met and voted 7-2."}]},
                  _context(services))
    assert result.ok and "source comparison" in result.output


# --------------------------------------------------------------------------- #
# Audio
# --------------------------------------------------------------------------- #

def _speech(words: int = 12, loud: int = 6) -> tuple[np.ndarray, list[prosody.Word]]:
    rate, chunks, timed, t = prosody.RATE, [], [], 0.0
    for index in range(words):
        amplitude, pitch = (0.6, 260.0) if index == loud else (0.08, 140.0)
        seconds = 0.35
        x = np.arange(int(seconds * rate)) / rate
        chunks += [amplitude * np.sin(2 * np.pi * pitch * x), np.zeros(int(0.12 * rate))]
        timed.append(prosody.Word(t, t + seconds, f"word{index}"))
        t += seconds + 0.12
    return np.concatenate(chunks).astype(np.float32), timed


def test_prosody_finds_the_emphasised_word():
    samples, words = _speech()
    delivery = prosody.measure(samples, words)
    markers = [m["word"] for m in delivery["emphasis_markers"]]
    assert markers == ["word6"]
    assert 120 < delivery["pitch"]["median_hz"] < 160
    assert delivery["rate"]["words_per_minute"] > 100


class FakeStt:
    def __init__(self, segments):
        self.segments = segments

    def model_name(self, quality="fast"):
        return "fake-whisper"

    def model_available(self, quality="fast"):
        return quality == "fast"

    def uses_fast_model(self, quality="fast"):
        return True

    def transcribe_words(self, data, language=None, quality="fast"):
        return self.segments


def test_analyze_audio_times_the_quotes(tmp_path, monkeypatch):
    from engine.assistant.speech import speech_to_text
    from engine.domains.humanities.argus.gateway import StubGateway
    from engine.domains.humanities.argus.pipeline import ArgusConfig
    from engine.domains.humanities.argus.service import ArgusService
    from engine.domains.humanities.argus.store import AnalysisStore

    samples, words = _speech(words=len(TEXT.split()), loud=3)
    spoken = TEXT.split()
    timed = [(w.start, w.end, token) for w, token in zip(words, spoken)]
    segments = [(timed[0][0], timed[-1][1], " ".join(spoken), timed)]
    monkeypatch.setattr(speech_to_text, "decode_audio", lambda data: samples)
    path = tmp_path / "rally.wav"
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(prosody.RATE)
        handle.writeframes((samples * 32767).astype(np.int16).tobytes())
    service = ArgusService(StubGateway(Script()), ArgusConfig(), AnalysisStore(tmp_path), FakeStt(segments))
    report, analysis_id = asyncio.run(service.analyze_audio(path))
    assert analysis_id and report["audio"]["transcript"] == " ".join(spoken)
    assert report["audio"]["delivery"]["emphasis_markers"][0]["word"] == spoken[3]
    assert report["method"]["passes"][:2] == ["transcription (Whisper)", "prosody"]
    timed_quotes = [q for row in report["detected_techniques"] for q in row["quotes"] if "start_s" in q]
    assert timed_quotes and all(q["end_s"] >= q["start_s"] for q in timed_quotes)
    assert any(row["delivered_with_emphasis"] for row in report["detected_techniques"])
    with pytest.raises(ValueError):
        asyncio.run(service.analyze_audio(tmp_path / "notes.docx"))


# --------------------------------------------------------------------------- #
# MCP
# --------------------------------------------------------------------------- #

def test_mcp_serve_offers_the_tools_when_named(services):
    from engine.integrations import mcp_server

    services.settings.integrations["mcp_serve"] = {"tools": ["argus_analyze_text", "argus_report"]}
    offered = mcp_server.exposed_tools(services)
    assert {"argus_analyze_text", "argus_report"} <= set(offered)


def test_standalone_mcp_server(tmp_path):
    from mcp import Client

    from engine.domains.humanities.argus.gateway import StubGateway
    from engine.domains.humanities.argus.pipeline import ArgusConfig
    from engine.domains.humanities.argus.server import build_server
    from engine.domains.humanities.argus.service import ArgusService
    from engine.domains.humanities.argus.store import AnalysisStore

    root = tmp_path / "docs"
    root.mkdir()
    (root / "speech.md").write_text(TEXT, encoding="utf-8")
    server = build_server(ArgusService(StubGateway(Script()), ArgusConfig(), AnalysisStore(tmp_path / "data")), [root])

    async def session():
        async with Client(server) as client:
            names = {tool.name for tool in (await client.list_tools()).tools}
            assert {"analyze_text", "analyze_audio", "compare_sources", "extract_techniques",
                    "generate_report"} <= names
            result = await client.call_tool("analyze_text", {"path": "speech.md"})
            assert not result.is_error
            analysis_id = result.structured_content["analysis_id"]
            assert result.structured_content["report"]["overall_manipulation_score"] >= 0
            report = await client.call_tool("generate_report", {"analysis_id": analysis_id})
            assert "Overall Manipulation Score" in report.content[0].text
            resource = await client.read_resource(f"argus://analyses/{analysis_id}")
            assert analysis_id in resource.contents[0].text
            refused = await client.call_tool("analyze_text", {"path": str(tmp_path / "data" / "x.txt")})
            assert refused.is_error and "outside the folders" in refused.content[0].text

    asyncio.run(session())
