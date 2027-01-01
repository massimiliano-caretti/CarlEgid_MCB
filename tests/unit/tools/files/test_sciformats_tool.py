"""
Wiring of the scientific readers: inspect_file / summarize_document / archives / uploads route the formats to
engine/formats/scientific_files (and leave vCards, plain CSVs... where they were), read_slide is offered only by keyword (prompts of
unrelated turns byte-identical), its policy, and a two-turn chat through the ChatRunner on a slide.
"""

from __future__ import annotations

import asyncio
import json
import zipfile

import pytest

from engine.formats.health.privacy import health_data_marked
from tests.integration import test_sciformats_samples as samples
from tests.unit.formats.health.test_medsignals_tool import selected


def make_context(services, conversation_id: str):
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        return None

    return ToolContext(conversation_id=conversation_id, model_name="m", services=services, emit=emit)


def test_inspect_and_summarize_route_to_the_science_readers(services, tmp_path):
    from engine.tools.files.inspect import InspectFileTool
    from engine.tools.media.understanding import SummarizeDocumentTool

    x, y = samples.synthetic_ir()
    expected = {samples.write_fasta(tmp_path / "a.fasta"): "N50 14",
                samples.write_vcf(tmp_path / "v.vcf.gz"): "Alleles by type: SNV 3",
                samples.write_fits(tmp_path / "i.fits"): "WCS celestial",
                samples.jcamp_affn(tmp_path / "s.jdx", x, y): "C=O stretch (ketones, carboxylic acids)",
                samples.write_pdb(tmp_path / "p.pdb"): "resolution: 1.80 Å"}
    for number, tool in enumerate((InspectFileTool(), SummarizeDocumentTool())):
        chat = f"sci-{number}"
        for path, text in expected.items():
            result = asyncio.run(tool.run({"path": str(path)}, make_context(services, chat)))
            assert result.ok and text in result.output, (tool.name, path.name, result.output)
        assert not health_data_marked(chat)                     # only slides are health data


def test_vcard_still_read_as_contacts(services, tmp_path):
    from engine.tools.files.inspect import InspectFileTool

    card = tmp_path / "contacts.vcf"
    card.write_text("BEGIN:VCARD\r\nVERSION:3.0\r\nFN:Ada Lovelace\r\nEND:VCARD\r\n")
    result = asyncio.run(InspectFileTool().run({"path": str(card)}, make_context(services, "vcard")))
    assert result.ok and "VCF file" not in result.output and "Variants" not in result.output
    assert "Lovelace" in result.output


def test_scientific_files_inside_an_archive(services, tmp_path):
    from engine.tools.files.inspect import InspectFileTool

    fasta = samples.write_fasta(tmp_path / "a.fasta")
    archive = tmp_path / "data.zip"
    with zipfile.ZipFile(archive, "w") as zipped:
        zipped.write(fasta, "seqs/a.fasta")
    result = asyncio.run(InspectFileTool().run({"path": str(archive)}, make_context(services, "zip")))
    assert "seqs/a.fasta" in result.output and "N50 14" in result.output


def test_upload_descriptions_and_the_switch(services, tmp_path):
    from engine.api.routes.files.files import describe_science_upload

    vcf = samples.write_vcf(tmp_path / "v.vcf")
    info = services.files.save_bytes("up-vcf", "v.vcf", vcf.read_bytes())
    described = asyncio.run(describe_science_upload(services, info))["description"]
    assert described == "VCF: 2 samples, 5 variants (SNV 3, deletion 1, insertion 1)"
    assert not health_data_marked("up-vcf")
    card = services.files.save_bytes("up-card", "c.vcf", b"BEGIN:VCARD\r\nFN:Ada\r\nEND:VCARD\r\n")
    assert asyncio.run(describe_science_upload(services, card))["description"] is None
    services.settings.science.describe_attachments = False
    info = services.files.save_bytes("up-vcf2", "v.vcf", vcf.read_bytes())
    assert asyncio.run(describe_science_upload(services, info))["description"] is None


def test_settings_defaults_and_policy(services):
    from engine.core.settings import ScienceSettings, get_settings

    defaults = ScienceSettings()
    assert defaults.describe_attachments is True and defaults.max_peaks == 25 and defaults.scan_mb == 256
    assert get_settings().science.thumbnail_px == defaults.thumbnail_px
    tool = services.tools.get("read_slide")
    assert tool is not None and tool.read_only
    assert services.permissions.policy_for("read_slide") == "auto"


@pytest.mark.parametrize("text", ["scrivi una poesia sul mare", "what's the weather tomorrow?",
                                  "summarize this pdf report", "fix the failing test in parser.py",
                                  "plot the sales data as a bar chart", "open the vcf with my contacts"])
def test_unrelated_turns_send_byte_identical_tools(text):
    from engine.agents.tool_choice.tool_selector import CORE_TOOLS
    from engine.tools.framework.registry import ToolRegistry, default_tools

    assert "read_slide" not in CORE_TOOLS
    with_tool = selected(ToolRegistry(), text, "c1")
    without = selected(ToolRegistry([t for t in default_tools() if t.name != "read_slide"]), text, "c1")
    assert "read_slide" not in [t.name for t in with_tool]
    assert json.dumps([t.schema() for t in with_tool]) == json.dumps([t.schema() for t in without])


@pytest.mark.parametrize("text", ["open case.svs", "describe this whole-slide image", "leggi il vetrino istologico",
                                  "the H&E slide from the scanner", "an Aperio scan", "lame histologique numérisée",
                                  "patologia digitale: apri il file .ndpi", "病理切片的图像"])
def test_slide_requests_get_the_tool(text):
    from engine.tools.framework.registry import ToolRegistry

    names = [t.name for t in selected(ToolRegistry(), text)]
    assert "read_slide" in names and "inspect_file" in names


def test_chat_turns_on_a_slide(services, tmp_path):
    from engine.agents.chat.runner import ChatTurnRequest
    from tests.unit.agents.strategy.test_requirements_attempts import drain
    from tests.unit.formats.scientific_files.test_sciformats_slides import SECRETS, write_svs
    from tests.unit.agents.chat.test_workflow_examples import MODEL, call, make_project, runner_with_small_model

    slide = write_svs(tmp_path / "case.svs")
    runner, fake, _ = runner_with_small_model(services, make_project(tmp_path), enabled=False)

    async def select(*args, **kwargs):
        return [services.tools.get("read_slide"), services.tools.get("inspect_file")]

    services.tool_selector.select = select

    async def scenario():
        conversation = services.conversations.create_conversation(model=MODEL)
        fake.scripts = [call("inspect_file", path=str(slide)),
                        {"message": {"content": "An Aperio slide at 20x."}, "done": True}]
        first = await drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation["id"], model=MODEL,
                                                               language="en", message="What is this slide?")))
        await asyncio.gather(*runner._background, return_exceptions=True)
        after_first = json.dumps(fake.calls[-1])
        fake.scripts = [call("read_slide", path=str(slide)),
                        {"message": {"content": "Tissue covers about a third."}, "done": True}]
        second = await drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation["id"], model=MODEL,
                                                                language="en", message="How much tissue?")))
        await asyncio.gather(*runner._background, return_exceptions=True)
        return conversation, first, second, after_first

    conversation, first, second, after_first = asyncio.run(scenario())
    for events in (first, second):
        assert events[-1]["type"] == "done" and not [e for e in events if e["type"] == "error"]
    last = json.dumps(fake.calls[-1])
    assert "vendor aperio" in after_first and "Tissue fraction" in last
    for secret in SECRETS:
        assert secret not in after_first and secret not in last
    assert health_data_marked(conversation["id"])
