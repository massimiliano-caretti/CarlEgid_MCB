"""
I58 wiring: HL7 v2 and FHIR files through read_health_file, inspect_file and summarize_document (masked, the
notice, the chat marked for the expert-call rule), the upload description, the knowledge extractors (masked text
for search) and a chat turn through the ChatRunner.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from engine.formats.health.privacy import NOT_A_MEDICAL_DEVICE, health_data_marked
from tests.unit.formats.health.test_medsignals_tool import make_context, selected
from tests.unit.formats.health.test_medsignals_records import ADT, BUNDLE, FHIR_SECRETS, ORU, SECRETS


def write_records(folder: Path) -> dict[str, Path]:
    hl7 = folder / "lab.hl7"
    hl7.write_text(ORU + ADT)
    bundle = folder / "bundle.json"
    bundle.write_text(json.dumps(BUNDLE))
    xml = folder / "patient.xml"
    xml.write_text('<Patient xmlns="http://hl7.org/fhir"><name><family value="Doe"/><given value="John"/></name>'
                   '<gender value="male"/><birthDate value="1970-01-01"/></Patient>')
    return {"hl7": hl7, "json": bundle, "xml": xml}


def test_records_through_every_reading_tool(services, tmp_path):
    from engine.tools.files.inspect import InspectFileTool
    from engine.tools.formats.health import ReadHealthFileTool
    from engine.tools.media.understanding import SummarizeDocumentTool

    expected = {"hl7": "ORU^R01 (unsolicited observation result)", "json": "FHIR Bundle (collection)",
                "xml": "Patient: name present (masked); gender male"}
    for number, tool in enumerate((InspectFileTool(), SummarizeDocumentTool(), ReadHealthFileTool())):
        for kind, path in write_records(tmp_path).items():
            chat = f"medrec-{number}-{kind}"
            result = asyncio.run(tool.run({"path": str(path)}, make_context(services, chat)))
            assert result.ok, (tool.name, kind, result.output)
            assert result.output.startswith(NOT_A_MEDICAL_DEVICE) and expected[kind] in result.output
            for secret in SECRETS + FHIR_SECRETS:
                assert secret not in result.output, (tool.name, kind, secret)
            assert result.files == [] and health_data_marked(chat)


def test_read_health_file_views_and_identifiers(services, tmp_path):
    from engine.tools.formats.health import ReadHealthFileTool

    paths = write_records(tmp_path)
    context = make_context(services)
    segments = asyncio.run(ReadHealthFileTool().run({"path": str(paths["hl7"]), "view": "segments"}, context))
    assert "PID-5 patient name: present (masked)" in segments.output and "OBX-6 units: mg/dL" in segments.output
    shown = asyncio.run(ReadHealthFileTool().run({"path": str(paths["json"]), "show_identifiers": True}, context))
    assert "name John Doe" in shown.output and "identifier mrn MRN-1" in shown.output
    services.settings.health.max_listed = 2
    limited = asyncio.run(ReadHealthFileTool().run({"path": str(paths["json"])}, context))
    assert "... 7 more resources" in limited.output
    broken = tmp_path / "broken.json"
    broken.write_text('{"resourceType": "Patient", ')
    failed = asyncio.run(ReadHealthFileTool().run({"path": str(broken)}, context))
    assert not failed.ok and NOT_A_MEDICAL_DEVICE in failed.output and "malformed" in failed.output
    plain = tmp_path / "plain.json"
    plain.write_text('{"name": "Doe"}')
    assert "is not a health file" in asyncio.run(ReadHealthFileTool().run({"path": str(plain)}, context)).output


def test_plain_json_and_xml_keep_their_old_path(services, tmp_path):
    """Files that are not health records are not touched by the new branch (inspect_file reads them as before)."""
    from engine.formats.health import is_health_file

    for name, text in (("data.json", '{"a": 1}'), ("page.xml", "<root><a/></root>"), ("notes.txt", "MSH is fun")):
        path = tmp_path / name
        path.write_text(text)
        assert not is_health_file(path), name


def test_uploaded_records_get_masked_descriptions(services, tmp_path):
    from engine.api.routes.files.files import describe_health_upload

    paths = write_records(tmp_path)
    info = services.files.save_bytes("upload-hl7", "lab.hl7", paths["hl7"].read_bytes())
    described = asyncio.run(describe_health_upload(services, info))["description"]
    assert described.startswith("HL7 v2: 2 messages: ORU^R01 (unsolicited observation result), ADT^A01")
    assert "Doe" not in described and health_data_marked("upload-hl7")
    info = services.files.save_bytes("upload-fhir", "bundle.json", paths["json"].read_bytes())
    described = asyncio.run(describe_health_upload(services, info))["description"]
    assert described.startswith("FHIR Bundle (collection) of 9 resources") and health_data_marked("upload-fhir")
    plain = services.files.save_bytes("upload-json", "data.json", b'{"a": 1}')
    assert asyncio.run(describe_health_upload(services, plain))["description"] is None
    assert not health_data_marked("upload-json")


def test_knowledge_extractors_index_masked_text(tmp_path):
    from engine.knowledge.loaders.documents import extractor_for, load_document_full

    paths = write_records(tmp_path)
    assert extractor_for(paths["hl7"]).name == "hl7"
    assert extractor_for(paths["json"]).name == "fhir" and extractor_for(paths["xml"]).name == "fhir"
    plain = tmp_path / "plain.json"
    plain.write_text('{"a": 1}')
    assert extractor_for(plain).name == "text"                                 # other JSON: unchanged
    hl7 = load_document_full(paths["hl7"])
    assert [s.location for s in hl7.sections] == ["message 1", "message 2"]
    assert "Cholesterol" in hl7.sections[0].text
    bundle = load_document_full(paths["json"])
    assert len(bundle.sections) == 9 and "Hemoglobin" in bundle.sections[1].text
    for document in (hl7, bundle, load_document_full(paths["xml"])):
        text = "\n".join(s.text for s in document.sections)
        for secret in ("Doe", "John", "MRN-1", "123456", "1970-01-01", "Main St"):
            assert secret not in text, secret


@pytest.mark.parametrize("text", ["parse this HL7 message", "leggi il messaggio hl7", "show the FHIR bundle",
                                  "open lab.hl7", "un bundle FHIR en JSON"])
def test_record_requests_get_the_tool(text):
    from engine.tools.framework.registry import ToolRegistry

    names = [t.name for t in selected(ToolRegistry(), text)]
    assert "read_health_file" in names and "inspect_file" in names


def test_chat_turn_reading_a_fhir_bundle(services, tmp_path):
    from engine.agents.chat.runner import ChatTurnRequest
    from tests.unit.agents.strategy.test_requirements_attempts import drain
    from tests.unit.agents.chat.test_workflow_examples import MODEL, call, make_project, runner_with_small_model

    paths = write_records(tmp_path)
    runner, fake, _ = runner_with_small_model(services, make_project(tmp_path), enabled=False)

    async def select(*args, **kwargs):
        return [services.tools.get("read_health_file"), services.tools.get("inspect_file")]

    services.tool_selector.select = select

    async def scenario():
        conversation = services.conversations.create_conversation(model=MODEL)
        fake.scripts = [call("inspect_file", path=str(paths["json"])),
                        {"message": {"content": "A Bundle of 9 resources; identifiers masked."}, "done": True}]
        first = await drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation["id"], model=MODEL,
                                                               language="en", message="What is in this FHIR bundle?")))
        await asyncio.gather(*runner._background, return_exceptions=True)
        after_first = json.dumps(fake.calls[-1])
        fake.scripts = [call("read_health_file", path=str(paths["hl7"]), view="segments"),
                        {"message": {"content": "Here are the HL7 segments."}, "done": True}]
        second = await drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation["id"], model=MODEL,
                                                                language="en", message="Now list the HL7 segments")))
        await asyncio.gather(*runner._background, return_exceptions=True)
        return conversation, first, second, after_first

    conversation, first, second, after_first = asyncio.run(scenario())
    for events in (first, second):
        assert events[-1]["type"] == "done" and not [e for e in events if e["type"] == "error"]
    assert "FHIR Bundle (collection)" in after_first and "MRN-1" not in after_first and "Doe" not in after_first
    last = json.dumps(fake.calls[-1])
    assert "PID-5 patient name: present (masked)" in last and "123456" not in last
    assert health_data_marked(conversation["id"])
