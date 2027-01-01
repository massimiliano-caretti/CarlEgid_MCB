"""
I36 diagrams, the tools and the wiring (engine/tools/media/diagrams.py, routes, knowledge, interface):

  - create_diagram from a JSON graph, a diagram text (a ```mermaid fence too) and a file (draw.io page, Markdown
    block): the requested formats in the chat's outputs folder (never overwritten), an SVG + PNG preview, the canvas
    preview (diagrams.open_canvas, off = no preview, same output text); conversion; readable errors; the policy of
    create_document; with Graphviz installed a .dot source is drawn by dot (skipped otherwise), with
    renderer: builtin always CarlEgid's drawing;
  - inspect_file and summarize_document describe draw.io / Mermaid / PlantUML / DOT files with a preview; an
    uploaded diagram gets a one-line description (diagrams.describe_attachments, off = none); the knowledge
    extractor reads them; a Word .dot template is not taken for a graph;
  - tool selection: offered by keyword only (several languages); the tools of unrelated turns are byte-identical
    with and without it;
  - a multi-turn ChatRunner turn: a scripted model draws a flowchart, then converts it to PlantUML;
  - POST /api/diagrams/render: a signed-in user and this computer get an SVG, a network guest 401, bad text 400;
  - the settings defaults; the web canvas files parse (node --check) and know the diagram preview.
"""

from __future__ import annotations

import asyncio
import json
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from engine.formats.diagrams import renderers

FLOW_JSON = {"kind": "flowchart", "direction": "TB", "title": "Release", "nodes": [
    {"id": "start", "label": "Start", "shape": "stadium"}, {"id": "test", "label": "Tests pass?", "shape": "diamond"},
    {"id": "ship", "label": "Ship", "group": "prod"}, {"id": "fix", "label": "Fix"}],
    "edges": [{"from": "start", "to": "test"}, {"from": "test", "to": "ship", "label": "yes"},
              {"from": "test", "to": "fix", "label": "no"}, {"from": "fix", "to": "test", "style": "dashed"}],
    "groups": [{"id": "prod", "label": "Production"}]}
DOT_TEXT = 'digraph G { rankdir=LR; a [label="Alpha"]; b; a -> b [label="go"]; b -> c; }'


def make_context(services, conversation_id="diagrams"):
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        return None

    return ToolContext(conversation_id=conversation_id, model_name="m", services=services, emit=emit)


def run_tool(services, arguments, conversation_id="diagrams"):
    from engine.tools.media.diagrams import CreateDiagramTool

    context = make_context(services, conversation_id)
    return asyncio.run(CreateDiagramTool().run(arguments, context)), context


# --------------------------------------------------------------------------- #
# create_diagram
# --------------------------------------------------------------------------- #

def test_create_from_json_writes_formats_and_preview(services):
    services.settings.diagrams.renderer = "builtin"
    result, context = run_tool(services, {"graph": FLOW_JSON, "filename": "release"})
    assert result.ok, result.output
    names = [Path(f).name for f in result.files]
    assert names == ["release.mmd", "release.drawio", "release.svg", "release.png"]
    outputs = context.workspace / "outputs"
    assert all((outputs / name).is_file() for name in names)
    assert "Diagram written from JSON graph" in result.output and "Preview drawn by CarlEgid's layout" in result.output
    assert "flowchart, direction TB: 4 nodes, 4 edges, 1 groups" in result.output
    assert "test -> ship: yes" in result.output and "Real renderers here:" in result.output
    mermaid_text = (outputs / "release.mmd").read_text()
    assert "flowchart TB" in mermaid_text and 'subgraph prod["Production"]' in mermaid_text
    preview = result.preview
    assert preview["preview_kind"] == "diagram" and preview["title"] == "Release"
    assert services.files.get(preview["svg_id"])["name"] == "release.svg"
    assert {f["format"] for f in preview["files"]} == {"mermaid", "drawio"}
    # a second run never overwrites
    again, _ = run_tool(services, {"graph": FLOW_JSON, "filename": "release", "formats": ["svg"]})
    assert [Path(f).name for f in again.files] == ["release_2.svg", "release_2.png"]


def test_open_canvas_off_keeps_the_output_and_drops_the_preview(services):
    services.settings.diagrams.renderer = "builtin"
    on, _ = run_tool(services, {"graph": FLOW_JSON, "filename": "a"}, "c-on")
    services.settings.diagrams.open_canvas = False
    off, _ = run_tool(services, {"graph": FLOW_JSON, "filename": "a"}, "c-off")
    assert on.preview is not None and off.preview is None
    assert on.output.replace("c-on", "chat") == off.output.replace("c-off", "chat")


def test_create_from_text_converts_between_syntaxes(services):
    services.settings.diagrams.renderer = "builtin"
    fenced = "Here:\n```mermaid\nsequenceDiagram\n  a->>b: hello\n  b-->>a: ok\n```\n"
    result, context = run_tool(services, {"text": fenced, "formats": ["plantuml", "dot", "json"], "filename": "talk"})
    assert result.ok, result.output
    outputs = context.workspace / "outputs"
    assert [Path(f).name for f in result.files] == ["talk.puml", "talk.dot", "talk.json", "talk.svg", "talk.png"]
    assert "a -> b : hello" in (outputs / "talk.puml").read_text()
    data = json.loads((outputs / "talk.json").read_text())
    assert [m["label"] for m in data["messages"]] == ["hello", "ok"]
    assert "Diagram written from Mermaid" in result.output and "1. a -> b: hello" in result.output


def test_create_from_files_drawio_page_and_markdown_block(services, tmp_path):
    from engine.formats.diagrams import drawio, mermaid

    services.settings.diagrams.renderer = "builtin"
    first = drawio.write(mermaid.parse("graph TD\n a --> b\n"))
    second = drawio.write(mermaid.parse("graph TD\n x --> y --> z\n"))
    pages = first.replace("</mxfile>", "") + second[second.index("<diagram"):].replace('name="Page-1"', 'name="Two"')
    source = tmp_path / "book.drawio"
    source.write_text(pages)
    result, _ = run_tool(services, {"path": str(source), "page": "2"})
    assert result.ok, result.output
    assert [Path(f).name for f in result.files] == ["book.mmd", "book.svg", "book.png"]
    assert "3 nodes, 2 edges" in result.output
    by_name, _ = run_tool(services, {"path": str(source), "page": "Two", "formats": ["dot"]})
    assert "3 nodes" in by_name.output
    notes = tmp_path / "notes.md"
    notes.write_text("# Plan\n```mermaid\ngraph LR\n p --> q\n```\n")
    result, _ = run_tool(services, {"path": str(notes)})
    assert result.ok and [Path(f).name for f in result.files][0] == "notes.drawio"


@pytest.mark.parametrize("arguments, expected", [
    ({}, "exactly one source"),
    ({"graph": FLOW_JSON, "text": "graph TD\n a-->b"}, "exactly one source"),
    ({"text": "hello world"}, "not a diagram"),
    ({"graph": {"nodes": [{"label": "x"}]}}, "needs an id"),
    ({"graph": FLOW_JSON, "formats": ["visio"]}, "unknown format"),
    ({"path": "/nonexistent/x.drawio"}, "file not found"),
    ({"text": "```mermaid\ngraph TD\n a-->b\n```", "page": "3"}, "does not exist"),
])
def test_errors_are_readable(services, arguments, expected):
    result, _ = run_tool(services, arguments)
    assert not result.ok and expected in result.output


def test_registered_with_the_document_policy(services):
    tool = services.tools.get("create_diagram")
    assert tool is not None and tool.group == "documents"
    assert services.permissions.policy_for("create_diagram") == services.permissions.policy_for("create_document") == "auto"
    taught = tool.description + json.dumps(tool.input_schema)      # what the model reads: description + schema
    for expected in ("kind", "nodes", "edges", "participants", "messages", "triangle", "mermaid", "plantuml", "drawio"):
        assert expected in taught, expected
    assert "create_diagram: x from graph -> dot" == tool.permission_summary({"graph": {}, "filename": "x", "formats": ["dot"]})


@pytest.mark.skipif(renderers.find_dot() is None, reason="Graphviz dot not installed")
def test_a_dot_source_is_drawn_by_graphviz_when_installed(services):
    services.settings.diagrams.renderer = "auto"
    result, context = run_tool(services, {"text": DOT_TEXT, "filename": "g"})
    assert result.ok, result.output
    assert "Preview drawn by Graphviz dot" in result.output
    svg = (context.workspace / "outputs" / "g.svg").read_text()
    assert "Generated by graphviz" in svg or "<!-- Generated by" in svg
    services.settings.diagrams.renderer = "builtin"
    builtin, context = run_tool(services, {"text": DOT_TEXT, "filename": "h"})
    assert "Preview drawn by CarlEgid's layout" in builtin.output
    assert "--gdg-bg" in (context.workspace / "outputs" / "h.svg").read_text()


# --------------------------------------------------------------------------- #
# Reading: inspect_file, summarize_document, uploads, knowledge
# --------------------------------------------------------------------------- #

def write_samples(tmp_path: Path) -> dict[str, Path]:
    from engine.formats.diagrams import drawio, mermaid

    files = {
        "flow.mmd": "flowchart LR\n a[Alpha] --> b{Beta}\n",
        "seq.puml": "@startuml\nAlice -> Bob : hi\n@enduml\n",
        "graph.dot": DOT_TEXT,
        "graph.gv": DOT_TEXT,
        "board.drawio": drawio.write(mermaid.parse("graph TD\n s[Service] --> d[(Data)]\n"), compressed=True),
    }
    paths = {}
    for name, text in files.items():
        paths[name] = tmp_path / name
        paths[name].write_text(text)
    return paths


def test_inspect_file_and_summarize_document_describe_diagrams(services, tmp_path):
    from engine.tools.files.inspect import InspectFileTool
    from engine.tools.media.understanding import SummarizeDocumentTool

    services.settings.diagrams.renderer = "builtin"
    expected = {"flow.mmd": ("Mermaid flowchart, direction LR: 2 nodes, 1 edges", "a \"Alpha\" [rect]"),
                "seq.puml": ("PlantUML sequence diagram: 2 participants, 1 messages", "1. Alice -> Bob: hi"),
                "graph.dot": ("Graphviz DOT graph, direction LR: 3 nodes, 2 edges", "a -> b: go"),
                "graph.gv": ("Graphviz DOT graph", "b -> c"),
                "board.drawio": ("draw.io flowchart", "s \"Service\" [rect]")}
    context = make_context(services)
    for name, path in write_samples(tmp_path).items():
        for tool in (InspectFileTool(), SummarizeDocumentTool()):
            result = asyncio.run(tool.run({"path": str(path)}, context))
            assert result.ok, (name, result.output)
            for text in expected[name]:
                assert text in result.output, (name, tool.name, text)
            assert any(Path(f).suffix == ".png" for f in result.files)
            assert result.preview and result.preview["preview_kind"] == "diagram"
    broken = tmp_path / "broken.mmd"
    broken.write_text("not mermaid at all")
    result = asyncio.run(InspectFileTool().run({"path": str(broken)}, context))
    assert not result.ok and "diagram not read" in result.output


def test_uploaded_diagram_gets_a_description(services, tmp_path):
    from engine.api.routes.files.files import describe_diagram_upload

    data = write_samples(tmp_path)["board.drawio"].read_bytes()
    info = services.files.save_bytes("upload-diagram", "board.drawio", data)
    described = asyncio.run(describe_diagram_upload(services, info))
    assert described["description"] == "draw.io flowchart, direction TB: 2 nodes, 1 edges"
    other = services.files.save_bytes("upload-diagram", "notes.txt", b"plain")
    assert asyncio.run(describe_diagram_upload(services, other))["description"] is None
    broken = services.files.save_bytes("upload-diagram", "broken.drawio", b"<mxfile><diagram>%%%</diagram></mxfile>")
    assert asyncio.run(describe_diagram_upload(services, broken))["description"] is None
    services.settings.diagrams.describe_attachments = False
    again = services.files.save_bytes("upload-diagram", "board2.drawio", data)
    assert asyncio.run(describe_diagram_upload(services, again))["description"] is None


def test_knowledge_extractor_reads_diagrams_and_leaves_word_templates(tmp_path):
    from engine.knowledge.loaders.documents import extractor_for, load_document_full

    paths = write_samples(tmp_path)
    for name in ("flow.mmd", "seq.puml", "graph.gv", "board.drawio"):
        assert extractor_for(paths[name]).name == "diagram", name
    document = load_document_full(paths["board.drawio"])
    assert "Service" in document.sections[0].text and "s -> d" in document.sections[0].text
    flow = load_document_full(paths["flow.mmd"])
    assert any("flowchart LR" in s.text for s in flow.sections)
    extractor = extractor_for(paths["graph.dot"])
    assert extractor is None or extractor.name != "diagram"           # .dot stays the Word template's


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
                                  "plot the sales data as a bar chart"])
def test_unrelated_turns_send_byte_identical_tools(text):
    from engine.agents.tool_choice.tool_selector import CORE_TOOLS
    from engine.tools.framework.registry import ToolRegistry, default_tools

    assert "create_diagram" not in CORE_TOOLS
    with_tool = selected(ToolRegistry(), text, "c1")
    without = selected(ToolRegistry([t for t in default_tools() if t.name != "create_diagram"]), text, "c1")
    assert "create_diagram" not in [t.name for t in with_tool]
    assert json.dumps([t.schema() for t in with_tool]) == json.dumps([t.schema() for t in without])


@pytest.mark.parametrize("text", ["draw a flowchart of the login", "fammi un diagramma di flusso", "crea un diagramma UML",
                                  "convert this mermaid to plantuml", "open architecture.drawio", "render graph.gv",
                                  "un diagramme de séquence", "ein Klassendiagramm bitte", "diagrama entidad relación",
                                  "нарисуй диаграмму", "画一个流程图", "シーケンス図を作って", "make an org chart",
                                  "draw an entity-relationship model"])
def test_diagram_requests_get_the_tool(text):
    from engine.tools.framework.registry import ToolRegistry

    names = [t.name for t in selected(ToolRegistry(), text)]
    assert "create_diagram" in names and "inspect_file" in names


# --------------------------------------------------------------------------- #
# Multi-turn through the ChatRunner
# --------------------------------------------------------------------------- #

def test_chat_turn_where_the_model_draws_then_converts(services, tmp_path):
    from engine.agents.chat.runner import ChatTurnRequest
    from tests.unit.agents.strategy.test_requirements_attempts import drain
    from tests.unit.agents.chat.test_workflow_examples import MODEL, call, make_project, runner_with_small_model

    services.settings.diagrams.renderer = "builtin"
    runner, fake, _ = runner_with_small_model(services, make_project(tmp_path), enabled=False)

    async def select(*args, **kwargs):
        return [services.tools.get("create_diagram"), services.tools.get("inspect_file")]

    services.tool_selector.select = select

    async def scenario():
        conversation = services.conversations.create_conversation(model=MODEL)
        fake.scripts = [call("create_diagram", graph=FLOW_JSON, filename="release"),
                        {"message": {"content": "Here is the flowchart (Mermaid, draw.io, SVG and PNG)."}, "done": True}]
        first = await drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation["id"], model=MODEL,
                                                               language="en", message="Draw a flowchart of the release")))
        await asyncio.gather(*runner._background, return_exceptions=True)
        mmd = next(a for m in services.conversations.list_messages(conversation["id"])
                   for a in (m.get("attachments") or []) if a.get("name") == "release.mmd")
        fake.scripts = [call("create_diagram", path=mmd["path"], formats=["plantuml"]),
                        {"message": {"content": "Converted to PlantUML."}, "done": True}]
        second = await drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation["id"], model=MODEL,
                                                                language="en", message="Now as a PlantUML diagram")))
        await asyncio.gather(*runner._background, return_exceptions=True)
        return conversation, first, second

    conversation, first, second = asyncio.run(scenario())
    for events in (first, second):
        assert events[-1]["type"] == "done"
        assert not [e for e in events if e["type"] == "error"]
    assert any(e["type"] == "preview" and e["preview"]["preview_kind"] == "diagram" for e in first)
    attachments = [a for m in services.conversations.list_messages(conversation["id"]) for a in (m.get("attachments") or [])]
    kinds = {a.get("name"): a.get("kind") for a in attachments}
    assert kinds.get("release.png") == "image" and "release.drawio" in kinds and "Release.puml" in kinds     # named after the title
    tool_messages = [m for m in services.conversations.list_messages(conversation["id"]) if m["role"] == "tool"]
    assert "Diagram written from JSON graph" in tool_messages[0]["content"]
    assert "Diagram written from Mermaid" in tool_messages[1]["content"]
    second_request = fake.calls[-2]
    assert any("Diagram written from JSON graph" in str(m.get("content")) for m in second_request)


# --------------------------------------------------------------------------- #
# The render route
# --------------------------------------------------------------------------- #

def test_render_route_access(isolated_settings):
    from engine.main import create_app

    app = create_app()
    with TestClient(app, client=("127.0.0.1", 50000)) as local:
        response = local.post("/api/diagrams/render", json={"text": "graph TD\n a --> b\n"})
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["svg"].startswith("<svg") and "flowchart" in body["summary"]
        assert local.post("/api/diagrams/render", json={"text": "not a diagram"}).status_code == 400
        assert local.post("/api/diagrams/render", json={"text": "x" * 300_000}).status_code == 413
        token = local.post("/api/auth/register", json={"username": "anna", "password": "segreta123-test-passphrase",
                                                       "display_name": "anna"}).json()["token"]
    with TestClient(app, client=("192.168.1.50", 50000)) as network:
        assert network.post("/api/diagrams/render", json={"text": "graph TD\n a --> b\n"}).status_code == 401
        signed = network.post("/api/diagrams/render", json={"text": "digraph { a -> b }", "format": "graphviz"},
                              headers={"Authorization": f"Bearer {token}"})
        assert signed.status_code == 200 and "<svg" in signed.json()["svg"]


# --------------------------------------------------------------------------- #
# Settings and the web interface
# --------------------------------------------------------------------------- #

def test_settings_defaults():
    from engine.core.settings import DiagramsSettings, get_settings

    defaults = DiagramsSettings()
    assert (defaults.describe_attachments, defaults.open_canvas, defaults.renderer, defaults.layout_engine) == (
        True, True, "auto", "builtin")
    assert get_settings().diagrams.renderer in ("auto", "builtin")


needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="node not available")
JS = Path(__file__).resolve().parents[4] / "interface" / "js" / "components"


@needs_node
def test_canvas_files_parse_and_know_the_diagram_preview():
    for name in ("diagram_view.js", "code_canvas.js"):
        subprocess.run(["node", "--check", str(JS / name)], check=True)
    canvas = (JS / "code_canvas.js").read_text()
    assert 'preview_kind === "diagram"' in canvas and "renderDiagramText" in canvas
    view = (JS / "diagram_view.js").read_text()
    for needle in ("safeSvg", "querySelectorAll(REMOVED_ELEMENTS)", "/api/diagrams/render", 'name.startsWith("on")'):
        assert needle in view
    css = (JS.parents[1] / "css" / "canvas.css").read_text()
    assert ".diagram-view .gdg" in css
