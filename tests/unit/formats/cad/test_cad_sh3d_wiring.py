"""
Where a Sweet Home 3D home is read: inspect_file and summarize_document (summary + plan PNG / SVG), read_file (the
summary as a read-only text), the knowledge extractors (indexable), the upload's one-line description, the
architecture agent's arch_read, and CarlEgid's MCP server (read_file / inspect_file are offered by default).
"""

from __future__ import annotations

import asyncio

from engine.integrations import mcp_server
from tests.unit.formats.cad.test_cad_sh3d import HOME_XML, make_sh3d


def _context(services):
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        return None

    conversation = services.conversations.create_conversation(model="m")
    return ToolContext(conversation_id=conversation["id"], model_name="m", services=services, emit=emit,
                       interactive=False)


def _home(tmp_path):
    return make_sh3d(tmp_path / "house.sh3d", {"Home": b"\xac\xed", "Home.xml": HOME_XML})


def test_inspect_file_and_summarize_document_give_the_summary_and_the_plan(services, tmp_path):
    from engine.tools.files.inspect import InspectFileTool
    from engine.tools.media.understanding import SummarizeDocumentTool

    home = _home(tmp_path)
    for tool in (InspectFileTool(), SummarizeDocumentTool()):
        result = asyncio.run(tool.run({"path": str(home)}, _context(services)))
        assert result.ok and "Bedroom [Ground]: 12 m²" in result.output
        assert sorted(f.suffix for f in result.files) == [".png", ".svg"]
        assert all(f.is_file() for f in result.files)
    old = make_sh3d(tmp_path / "old.sh3d", {"Home": b"\xac\xed\x00\x05"})
    refused = asyncio.run(InspectFileTool().run({"path": str(old)}, _context(services)))
    assert not refused.ok and "older than 5.3" in refused.output


def test_read_file_and_the_knowledge_extractor(services, tmp_path):
    from engine.knowledge.loaders.documents import SUPPORTED_EXTENSIONS
    from engine.knowledge.loaders.documents.registry import load_document_full
    from engine.tools.files.files import ReadFileTool

    home = _home(tmp_path)
    assert ".sh3d" in SUPPORTED_EXTENSIONS
    document = load_document_full(home)
    assert document.extractor == "sh3d" and "Rooms (3):" in document.sections[0].text
    result = asyncio.run(ReadFileTool().run({"path": str(home)}, _context(services)))
    assert result.ok and "[Summary of house.sh3d" in result.output and "Study [First]: 9 m²" in result.output


def test_upload_description_and_arch_read(services, tmp_path):
    from engine.api.routes.files.files import describe_cad_upload
    from engine.domains.engineering.architecture.tools import ArchReadTool

    home = _home(tmp_path)
    conversation = services.conversations.create_conversation(model="m")
    info = services.files.save_bytes(conversation["id"], "house.sh3d", home.read_bytes(), origin="upload")
    described = asyncio.run(describe_cad_upload(services, info))
    assert described["description"].startswith("Sweet Home 3D home: 2 levels, 3 rooms (29.0 m²), 4 walls, 2 doors/windows")
    result = asyncio.run(ArchReadTool().run({"action": "sh3d", "path": str(home)}, _context(services)))
    assert result.ok and '"floor_area_m2": 20.0' in result.output
    assert sorted(f.name for f in result.files) == ["house_plan.png", "house_plan.svg"]


def _mcp(services, conversation, name, arguments):
    async def emit(event):
        return None
    return asyncio.run(mcp_server.run_call(services, conversation, None, name, arguments, emit))


def test_mcp_serve_reads_a_home_through_read_file_and_inspect_file(services, tmp_path):
    assert {"read_file", "inspect_file"} <= set(mcp_server.DEFAULT_TOOLS)
    home = _home(tmp_path)
    conversation = {**services.conversations.create_conversation(), "code_folder": str(tmp_path)}
    read = _mcp(services, conversation, "read_file", {"path": str(home)})
    assert read.ok and "Bedroom [Ground]: 12 m², perimeter 14 m" in read.output
    inspected = _mcp(services, conversation, "inspect_file", {"path": str(home)})
    assert inspected.ok and "Levels (2):" in inspected.output and "floor area 20 m²" in inspected.output
    event = mcp_server.result_event("inspect_file", inspected)
    assert sorted(path.rsplit(".", 1)[1] for path in event["files"]) == ["png", "svg"]


def test_mcp_serve_offers_sh3d_edit_beside_the_defaults_once_allowed(services):
    services.settings.integrations["mcp_serve"] = {"allow_modifying": ["sh3d_edit"]}
    offered = mcp_server.exposed_tools(services)
    assert "sh3d_edit" in offered and set(mcp_server.DEFAULT_TOOLS) <= set(offered)
    services.settings.integrations["mcp_serve"] = {}
    assert "sh3d_edit" not in mcp_server.exposed_tools(services)       # a tool that writes: never by default
