"""
The artifact tools (engine/tools/artifacts, docs/ARTIFACTS.md §6): registered with canonical definitions, keyword-only
(offered when the request names an artifact, a web page or a dashboard, in the interface languages, not for "page 3 of
the PDF"), each acting on the turn's own user's artifacts; an update on an older version names the current one.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from engine.agents.tool_choice.tool_selector.keywords import KEYWORD_ONLY_TOOLS, keyword_tool_names
from engine.assistant.artifacts.store import ArtifactStore
from engine.storage.database import Database
from engine.tools.artifacts.artifact_list import ArtifactListTool
from engine.tools.artifacts.artifact_publish import ArtifactPublishTool
from engine.tools.artifacts.artifact_read import ArtifactReadTool
from engine.tools.framework.base import ToolContext

NAMES = ("artifact_publish", "artifact_read", "artifact_list")


@pytest.fixture()
def svc(tmp_path):
    database = Database(tmp_path / "main.db")
    settings = SimpleNamespace(paths=SimpleNamespace(data_dir=tmp_path))
    yield SimpleNamespace(database=database, settings=settings, artifacts=ArtifactStore(database, tmp_path / "artifacts"))
    database.close()


def run(tool, svc, arguments, user_id="u1", restricted=False):
    async def emit(event):
        return None

    context = ToolContext(conversation_id="c" * 32, model_name="m", services=svc, emit=emit, user_id=user_id,
                          restricted=restricted)
    return asyncio.run(tool.run(arguments, context))


def test_registered_keyword_only_with_canonical_definitions():
    from engine.tools.framework.registry import default_tools

    registered = {tool.name: tool for tool in default_tools()}
    for name in NAMES:
        assert name in registered and name in KEYWORD_ONLY_TOOLS
        definition = registered[name].definition().to_mcp()
        assert definition["inputSchema"]["type"] == "object" and definition["annotations"]["openWorldHint"] is False
    assert registered["artifact_read"].read_only and not registered["artifact_publish"].read_only


@pytest.mark.parametrize("request_text", ["crea un artefatto con il grafico", "make an artifact of this",
                                          "fammi una dashboard delle vendite", "une page web interactive",
                                          "un tableau de bord", "una página web", "erstelle ein artefakt",
                                          "сделай дашборд", "做一个网页", "ダッシュボードを作って"])
def test_offered_on_the_words_of_every_language(request_text):
    assert set(NAMES) <= set(keyword_tool_names(request_text.lower()))


@pytest.mark.parametrize("request_text", ["leggi la pagina 3 del pdf", "what is on page 12?", "artificial intelligence"])
def test_not_offered_on_unrelated_words(request_text):
    assert not set(NAMES) & set(keyword_tool_names(request_text.lower()))


def test_publish_read_list_and_the_conflict_message(svc):
    created = run(ArtifactPublishTool(), svc, {"title": "Sales", "content": "<h1>Q1</h1>", "kind": "page",
                                               "description": "the quarter", "capabilities": ["db"]})
    assert created.ok and created.output.startswith('Created the artifact "Sales" (page, version 1')
    card = created.cards[0]
    assert card["kind"] == "artifact" and card["version"] == 1 and card["url"] == f"/a/{card['id']}/"
    record = svc.artifacts.get(card["id"])
    assert record["user_id"] == "u1" and record["conversation_id"] == "c" * 32 and record["capabilities"] == {"db": True}
    updated = run(ArtifactPublishTool(), svc, {"artifact_id": card["id"], "content": "<h1>Q2</h1>",
                                               "files": [{"path": "data.json", "content": "[1, 2]"}], "base_version": 1})
    assert updated.ok and "version 2" in updated.output
    stale = run(ArtifactPublishTool(), svc, {"artifact_id": card["id"], "content": "x", "base_version": 1})
    assert not stale.ok and "version 2 is the current one" in stale.output
    read = run(ArtifactReadTool(), svc, {"artifact_id": card["id"]})
    assert read.ok and "<h1>Q2</h1>" in read.output and "data.json" in read.output and "2 " in read.output
    old = run(ArtifactReadTool(), svc, {"artifact_id": card["id"], "version": 1})
    assert "<h1>Q1</h1>" in old.output
    listed = run(ArtifactListTool(), svc, {})
    assert listed.ok and card["id"] in listed.output and "Sales" in listed.output


def test_another_users_artifact_is_not_found(svc):
    created = run(ArtifactPublishTool(), svc, {"title": "Mine", "content": "<p>x</p>"})
    artifact_id = created.cards[0]["id"]
    for tool, arguments in ((ArtifactReadTool(), {"artifact_id": artifact_id}),
                            (ArtifactPublishTool(), {"artifact_id": artifact_id, "content": "taken"})):
        refused = run(tool, svc, arguments, user_id="u2")
        assert not refused.ok and "not found" in refused.output.lower()
    assert run(ArtifactListTool(), svc, {}, user_id="u2").output == "No artifact found."
    guest = run(ArtifactPublishTool(), svc, {"title": "Guest", "content": "<p>g</p>"}, user_id=None)
    remote_guest = run(ArtifactReadTool(), svc, {"artifact_id": guest.cards[0]["id"]}, user_id=None, restricted=True)
    assert not remote_guest.ok


def test_a_document_and_a_refused_path(svc):
    document = run(ArtifactPublishTool(), svc, {"title": "Notes", "kind": "document", "content": "# Notes"})
    files = set(svc.artifacts.manifest(document.cards[0]["id"], 1)) if document.ok else set()
    assert document.ok and {p for p in files if not p.startswith("_build/")} == {"index.md", "index.html"}
    assert all(p.startswith("_build/document-format.") for p in files if p.startswith("_build/"))   # editor, on demand
    refused = run(ArtifactPublishTool(), svc, {"title": "Bad", "files": [{"path": "../x.html", "content": "x"}]})
    assert not refused.ok and "Invalid file path" in refused.output


@pytest.mark.parametrize("kind, entry, content", [
    ("react", "App.jsx", "export default function App() { return <p>hi</p>; }"),
    ("mermaid", "diagram.mmd", "flowchart LR\n  A --> B"),
    ("svg", "image.svg", '<svg xmlns="http://www.w3.org/2000/svg"><rect width="4" height="4"/></svg>'),
    ("code", "snippet.txt", "plain text"),
])
def test_content_becomes_the_kinds_entry_file(svc, kind, entry, content):
    made = run(ArtifactPublishTool(), svc, {"title": "K", "kind": kind, "content": content})
    assert made.ok, made.output
    manifest = svc.artifacts.manifest(made.cards[0]["id"], 1)
    assert entry in manifest and "index.html" in manifest
