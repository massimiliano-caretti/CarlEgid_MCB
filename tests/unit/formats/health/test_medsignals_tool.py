"""
I57 wiring: read_health_file, inspect_file / summarize_document on biosignals, the upload description, the
keyword-only selection, the shared health-data marker (engine/formats/health/privacy.py) and the expert-call rule
(a chat that read health files always asks, with a health-data warning, even with expert_calls_approval auto).
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from engine.formats.health.edf import write_edf
from engine.formats.health.privacy import NOT_A_MEDICAL_DEVICE, health_data_marked, mark_health_data
from engine.formats.health.wfdb import write_wfdb

PATIENT = "MCH-0234567 F 02-MAY-1951 Haagse_Harry"


def make_context(services, conversation_id="medsignals"):
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        return None

    return ToolContext(conversation_id=conversation_id, model_name="m", services=services, emit=emit)


def sample_edf(folder: Path) -> Path:
    t = np.arange(0, 30, 1 / 128)
    return write_edf(folder / "sleep.edf", [("C3-A2", "uV", 128, 40 * np.sin(2 * np.pi * 2 * t)),
                                            ("EOG", "uV", 128, 20 * np.cos(2 * np.pi * 0.5 * t))],
                     patient=PATIENT, recording="Startdate 02-MAR-2002 X NN Telemetry03",
                     annotations=[(5, 30, "Sleep stage W")])


def sample_wfdb(folder: Path) -> Path:
    t = np.arange(0, 12, 1 / 250)
    return write_wfdb(folder, "rec", [("II", np.exp(-((t % 1) - 0.5) ** 2 / 0.0005))], 250, fmt=212)


# --------------------------------------------------------------------------- #
# The shared marker
# --------------------------------------------------------------------------- #

def test_privacy_marker_on_contexts_and_chat_ids():
    context = SimpleNamespace(conversation_id="chat-marker-1")
    assert not health_data_marked(context) and not health_data_marked("chat-marker-1")
    mark_health_data(context)
    assert context.sensitive_health_data is True
    assert health_data_marked(context) and health_data_marked("chat-marker-1")
    assert health_data_marked(SimpleNamespace(conversation_id="chat-marker-1"))      # a later turn of the same chat
    assert not health_data_marked("another-chat") and not health_data_marked(None)
    mark_health_data("chat-marker-2")
    assert health_data_marked(SimpleNamespace(conversation_id="chat-marker-2"))
    mark_health_data(None)
    mark_health_data(SimpleNamespace(conversation_id=""))                            # no chat: only the object


# --------------------------------------------------------------------------- #
# Tools
# --------------------------------------------------------------------------- #

def test_inspect_summarize_and_read_health_file_mask_and_mark(services, tmp_path):
    from engine.tools.files.inspect import InspectFileTool
    from engine.tools.formats.health import ReadHealthFileTool
    from engine.tools.media.understanding import SummarizeDocumentTool

    paths = [sample_edf(tmp_path), sample_wfdb(tmp_path)]
    for number, tool in enumerate((InspectFileTool(), SummarizeDocumentTool(), ReadHealthFileTool())):
        for path in paths:
            chat = f"medsig-tool-{number}-{path.suffix[1:]}"
            context = make_context(services, chat)
            result = asyncio.run(tool.run({"path": str(path)}, context))
            assert result.ok, (tool.name, result.output)
            assert result.output.startswith(NOT_A_MEDICAL_DEVICE)
            assert "Haagse" not in result.output and "MCH-0234567" not in result.output
            assert [Path(f).suffix for f in result.files] == [".png"]
            assert Path(result.files[0]).parent == context.workspace / "outputs"
            assert health_data_marked(chat) and context.sensitive_health_data
    edf = asyncio.run(ReadHealthFileTool().run({"path": str(paths[0])}, make_context(services)))
    assert "name present (masked)" in edf.output and "Sleep stage W" in edf.output and "C3-A2 (128 Hz, uV)" in edf.output
    assert "Traces 0-10 s of 2 channels" in edf.output


def test_read_health_file_options(services, tmp_path):
    from engine.tools.formats.health import ReadHealthFileTool

    path = sample_edf(tmp_path)
    context = make_context(services)
    shown = asyncio.run(ReadHealthFileTool().run({"path": str(path), "show_identifiers": True, "plot": False}, context))
    assert "Haagse Harry" in shown.output and shown.files == []
    window = asyncio.run(ReadHealthFileTool().run({"path": str(path), "channels": ["EOG"], "start_s": 20,
                                                   "duration_s": 5}, context))
    assert "Traces 20-25 s of 1 channels" in window.output and window.files
    late = asyncio.run(ReadHealthFileTool().run({"path": str(path), "start_s": 99}, context))
    assert "No plot" in late.output
    services.settings.health.plot_max_channels = 1
    limited = asyncio.run(ReadHealthFileTool().run({"path": str(path)}, context))
    assert "first 1 of 2 channels" in limited.output
    missing = asyncio.run(ReadHealthFileTool().run({"path": str(tmp_path / "none.edf")}, context))
    assert not missing.ok
    text = tmp_path / "notes.txt"
    text.write_text("hello")
    assert "is not a health file" in asyncio.run(ReadHealthFileTool().run({"path": str(text)}, context)).output
    bad = tmp_path / "bad.edf"
    bad.write_bytes(b"0       " + b"x" * 300)
    failed = asyncio.run(ReadHealthFileTool().run({"path": str(bad)}, context))
    assert not failed.ok and NOT_A_MEDICAL_DEVICE in failed.output and "not read" in failed.output
    services.settings.health.max_file_mb = 0
    too_big = asyncio.run(ReadHealthFileTool().run({"path": str(path)}, context))
    assert not too_big.ok and "health.max_file_mb" in too_big.output


def test_registered_read_only_with_an_auto_policy(services):
    tool = services.tools.get("read_health_file")
    assert tool is not None and tool.read_only
    assert services.permissions.policy_for("read_health_file") == "auto"
    assert "show_identifiers" in tool.input_schema["properties"] and "not a medical device" in tool.description


def test_uploaded_recording_gets_a_masked_description_and_marks_the_chat(services, tmp_path):
    from engine.api.routes.files.files import describe_health_upload, upload_describers

    assert describe_health_upload in upload_describers()
    data = sample_edf(tmp_path).read_bytes()
    info = services.files.save_bytes("upload-health", "sleep.edf", data)
    described = asyncio.run(describe_health_upload(services, info))
    assert described["description"].startswith("EDF+C recording: 2 channels (C3-A2, EOG), 30 s")
    assert "Haagse" not in described["description"] and NOT_A_MEDICAL_DEVICE in described["description"]
    assert health_data_marked("upload-health")
    other = services.files.save_bytes("upload-other", "notes.txt", b"plain")
    assert asyncio.run(describe_health_upload(services, other))["description"] is None
    assert not health_data_marked("upload-other")
    services.settings.health.describe_attachments = False
    again = services.files.save_bytes("upload-health-2", "sleep2.edf", data)
    assert asyncio.run(describe_health_upload(services, again))["description"] is None
    assert health_data_marked("upload-health-2")                                  # marked even without a description


def test_settings_defaults():
    from engine.core.settings import HealthSettings, _build_settings

    defaults = HealthSettings()
    assert (defaults.describe_attachments, defaults.plot_seconds, defaults.plot_max_channels) == (True, 10.0, 16)
    assert _build_settings({}).health == defaults
    assert _build_settings({"health": {"plot_px": 900}}).health.plot_px == 900


# --------------------------------------------------------------------------- #
# Tool selection: keyword only, unrelated prompts byte-identical
# --------------------------------------------------------------------------- #

class SameVector:
    async def embed(self, model, texts):
        return [[1.0, 0.0, 0.0] for _ in texts]


def selected(registry, text, conversation_id=None):
    from engine.agents.tool_choice.tool_selector import ToolSelector

    selector = ToolSelector(registry, SameVector(), "embed-model")
    return asyncio.run(selector.select(text, computer_access=True, conversation_id=conversation_id))


@pytest.mark.parametrize("text", ["scrivi una poesia sul mare", "what's the weather tomorrow?",
                                  "summarize this pdf report", "fix the failing test in parser.py",
                                  "EDF raised its electricity prices", "plot the sales data as a bar chart"])
def test_unrelated_turns_send_byte_identical_tools(text):
    from engine.agents.tool_choice.tool_selector import CORE_TOOLS
    from engine.tools.framework.registry import ToolRegistry, default_tools

    assert "read_health_file" not in CORE_TOOLS
    with_tool = selected(ToolRegistry(), text, "c1")
    without = selected(ToolRegistry([t for t in default_tools() if t.name != "read_health_file"]), text, "c1")
    assert "read_health_file" not in [t.name for t in with_tool]
    assert json.dumps([t.schema() for t in with_tool]) == json.dumps([t.schema() for t in without])


@pytest.mark.parametrize("text", ["open sleep.edf", "read this EDF file", "plot the EEG", "show the ECG traces",
                                  "apri il file .bdf", "leggi l'elettrocardiogramma", "the PhysioNet record 100.hea",
                                  "load the WFDB record", "an HL7 aECG xml", "électrocardiogramme du patient",
                                  "das Elektrokardiogramm", "心电图文件"])
def test_health_requests_get_the_tool(text):
    from engine.tools.framework.registry import ToolRegistry

    names = [t.name for t in selected(ToolRegistry(), text)]
    assert "read_health_file" in names and "inspect_file" in names


# --------------------------------------------------------------------------- #
# Expert calls: a chat that read health data always asks, with the warning
# --------------------------------------------------------------------------- #

def test_expert_call_in_a_health_chat_asks_even_with_auto(services, monkeypatch):
    services.settings.medimaging.remote_calls = "ask"   # the dialog mode, written on purpose (default: refuse)
    from engine.agents.strategy import expert_call as ec
    from engine.security.permissions.permission_manager import ALLOW_ONCE, DENY
    from tests.unit.security.permissions.test_misc_expert_approval import answering, configure
    from tests.unit.agents.strategy.test_models_expert_call import fake_transport

    configure(services, monkeypatch, approval="auto")
    sent = fake_transport(monkeypatch)
    seen = []
    mark_health_data("health-expert-a")
    session = ec.session_for(services, SimpleNamespace(restricted=False, conversation_id="health-expert-a"), "task",
                             answering(services, DENY, seen))
    asyncio.run(session.ask(ec.STUCK, "", "payload"))
    [request] = [e for e in seen if e.type == "permission_request"]
    assert request.data["summary"].startswith("HEALTH DATA WARNING") and request.data["arguments"]["health_data"]
    assert sent == [] and session.denied == 1                                     # denied: nothing left
    seen.clear()
    approved = ec.session_for(services, SimpleNamespace(restricted=False, conversation_id="health-expert-a"), "task",
                              answering(services, ALLOW_ONCE, seen))
    assert asyncio.run(approved.ask(ec.STUCK, "", "payload")).startswith("Root cause") and len(sent) == 1
    # an unmarked chat with auto: unchanged, sent without asking
    seen.clear()
    plain = ec.session_for(services, SimpleNamespace(restricted=False, conversation_id="health-expert-b"), "task",
                           answering(services, DENY, seen))
    asyncio.run(plain.ask(ec.STUCK, "", "payload"))
    assert len(sent) == 2 and not [e for e in seen if e.type == "permission_request"]


def test_expert_call_ask_mode_in_a_health_chat_shows_the_warning(services, monkeypatch):
    services.settings.medimaging.remote_calls = "ask"   # the dialog mode, written on purpose (default: refuse)
    from engine.agents.strategy import expert_call as ec
    from engine.security.permissions.permission_manager import DENY
    from tests.unit.security.permissions.test_misc_expert_approval import answering, configure
    from tests.unit.agents.strategy.test_models_expert_call import fake_transport

    configure(services, monkeypatch)
    fake_transport(monkeypatch)
    seen = []
    session = ec.session_for(services, SimpleNamespace(restricted=False, conversation_id="health-expert-c"), "task",
                             answering(services, DENY, seen))
    asyncio.run(session.ask(ec.STUCK, "", "payload"))
    assert not [e for e in seen if e.type == "permission_request"][0].data["summary"].startswith("HEALTH")
    mark_health_data("health-expert-c")
    seen.clear()
    asyncio.run(session.ask(ec.STUCK, "", "payload"))
    assert [e for e in seen if e.type == "permission_request"][0].data["summary"].startswith("HEALTH DATA WARNING")


# --------------------------------------------------------------------------- #
# Multi-turn through the ChatRunner
# --------------------------------------------------------------------------- #

def test_chat_turns_reading_a_recording_masked_then_on_request(services, tmp_path):
    from engine.agents.chat.runner import ChatTurnRequest
    from tests.unit.agents.strategy.test_requirements_attempts import drain
    from tests.unit.agents.chat.test_workflow_examples import MODEL, call, make_project, runner_with_small_model

    path = sample_edf(tmp_path)
    runner, fake, _ = runner_with_small_model(services, make_project(tmp_path), enabled=False)

    async def select(*args, **kwargs):
        return [services.tools.get("read_health_file"), services.tools.get("inspect_file")]

    services.tool_selector.select = select

    async def scenario():
        conversation = services.conversations.create_conversation(model=MODEL)
        fake.scripts = [call("read_health_file", path=str(path)),
                        {"message": {"content": "Two channels, 30 s; the patient's identifiers are masked."},
                         "done": True}]
        first = await drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation["id"], model=MODEL,
                                                               language="en", message="Read the EDF file sleep.edf")))
        await asyncio.gather(*runner._background, return_exceptions=True)
        after_first = fake.calls[-1]
        fake.scripts = [call("read_health_file", path=str(path), show_identifiers=True, plot=False),
                        {"message": {"content": "The name in the file is shown above."}, "done": True}]
        second = await drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation["id"], model=MODEL,
                                                                language="en",
                                                                message="Show me the patient name in the EDF")))
        await asyncio.gather(*runner._background, return_exceptions=True)
        return conversation, first, second, after_first

    conversation, first, second, after_first = asyncio.run(scenario())
    for events in (first, second):
        assert events[-1]["type"] == "done" and not [e for e in events if e["type"] == "error"]
    seen_by_model = json.dumps(after_first)
    assert "name present (masked)" in seen_by_model and "Haagse" not in seen_by_model
    assert NOT_A_MEDICAL_DEVICE in seen_by_model
    assert "Haagse Harry" in json.dumps(fake.calls[-1])                            # shown only when asked
    assert health_data_marked(conversation["id"])
    attachments = [a for m in services.conversations.list_messages(conversation["id"]) for a in (m.get("attachments") or [])]
    assert any(a.get("name", "").endswith("_traces.png") for a in attachments)
