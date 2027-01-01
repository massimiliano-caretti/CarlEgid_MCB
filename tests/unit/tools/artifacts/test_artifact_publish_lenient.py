"""
artifact_publish as a small local model calls it (engine/tools/artifacts/publish_args.py): kind synonyms in other
languages, files as a dict or one object, `content` as the kind's own file, and partial `edits` [{old, new}] (each old
found once; a mismatch names the nearest line and publishes nothing).
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from engine.assistant.artifacts.store import ArtifactStore
from engine.storage.database import Database
from engine.tools.artifacts.artifact_publish import ArtifactPublishTool
from engine.tools.artifacts.publish_args import apply_edits, files_of, kind_of
from engine.tools.framework.arguments import tool_argument_check
from engine.tools.framework.base import ToolContext


@pytest.fixture()
def svc(tmp_path):
    database = Database(tmp_path / "main.db")
    settings = SimpleNamespace(paths=SimpleNamespace(data_dir=tmp_path))
    yield SimpleNamespace(database=database, settings=settings, artifacts=ArtifactStore(database, tmp_path / "artifacts"))
    database.close()


def run(svc, arguments):
    async def emit(event):
        return None

    context = ToolContext(conversation_id="c" * 32, model_name="m", services=svc, emit=emit, user_id="u1")
    return asyncio.run(ArtifactPublishTool().run(arguments, context))


@pytest.mark.parametrize("value, kind", [
    ("spreadsheet", "spreadsheet"), ("Foglio di calcolo", "spreadsheet"), ("tabella", "spreadsheet"),
    ("presentazione", "slides"), ("Präsentation", "slides"), ("lavagna", "whiteboard"), ("diagramma", "mermaid"),
    ("cruscotto", "dashboard"), ("markdown", "document"), ("html", "page"), ("jsx", "react"), ("таблица", "spreadsheet"),
    ("nonsense", None), ("", None),
])
def test_kind_synonyms(value, kind):
    assert kind_of(value) == kind


def test_files_in_every_shape():
    assert files_of([{"path": "a.md", "content": "x"}]) == [{"path": "a.md", "content": "x"}]
    assert files_of({"path": "a.md", "content": "x"}) == [{"path": "a.md", "content": "x"}]
    assert files_of({"a.md": "x", "b.css": "y"}) == [{"path": "a.md", "content": "x"}, {"path": "b.css", "content": "y"}]
    assert files_of([{"a.md": "x"}]) == [{"path": "a.md", "content": "x"}]
    assert files_of(None) == [] and files_of("x") == []


def test_the_schema_accepts_files_as_a_dict_and_kind_in_italian():
    tool = ArtifactPublishTool()
    checked = tool_argument_check(tool, {"kind": "foglio di calcolo", "title": "S", "files": {"sheet.csv": "a,b"}}, True)
    assert not checked.violations, checked.violations


def test_publish_with_an_italian_kind_and_files_as_a_dict(svc):
    made = run(svc, {"kind": "foglio di calcolo", "title": "Spesa", "files": {"sheet.csv": "voce,prezzo\npane,2"}})
    assert made.ok, made.output
    assert made.cards[0]["artifact_kind"] == "spreadsheet"
    unknown = run(svc, {"kind": "astronave", "title": "X", "content": "x"})
    assert not unknown.ok and "spreadsheet" in unknown.output


def test_content_goes_to_the_kind_file(svc):
    for kind, content in (("document", "# Guida\n\ntesto"), ("spreadsheet", "a,b\n1,=A2*2"),
                          ("whiteboard", "note: a\nnote: b\narrow: a -> b"), ("slides", "# A\n- x\n# B\n- y")):
        made = run(svc, {"kind": kind, "title": kind, "content": content})
        assert made.ok and made.cards[0]["artifact_kind"] == kind, (kind, made.output)


def test_edits_change_a_piece_and_report_a_mismatch(svc):
    made = run(svc, {"kind": "document", "title": "Lista", "content": "# Spesa\n\n- pane\n- latte\n"})
    artifact_id = made.cards[0]["id"]
    changed = run(svc, {"artifact_id": artifact_id, "edits": [{"old": "# Spesa", "new": "# Spesa di sabato"},
                                                             {"old": "- latte", "new": "- latte\n- caffè"}]})
    assert changed.ok and "version 2" in changed.output
    text = svc.artifacts.read_file(artifact_id, 2, "index.md")[0].decode()
    assert text == "# Spesa di sabato\n\n- pane\n- latte\n- caffè\n"
    missing = run(svc, {"artifact_id": artifact_id, "edits": [{"old": "- latte intero", "new": "- olio"}]})
    assert not missing.ok and "not in index.md" in missing.output and "nearest line is: \"- latte\"" in missing.output
    twice = run(svc, {"artifact_id": artifact_id, "edits": [{"old": "- ", "new": "* "}]})
    assert not twice.ok and "found 3 times" in twice.output
    assert svc.artifacts.get(artifact_id)["current_version"] == 2              # nothing published by the failures
    creating = run(svc, {"title": "x", "edits": [{"old": "a", "new": "b"}]})
    assert not creating.ok and "artifact_id" in creating.output


def test_apply_edits_on_given_files_and_the_spaces_of_the_model():
    def read(path):
        return path or "index.md", "# A\n\nuno\n"

    files, problem = apply_edits([{"old": "  uno  ", "new": "due"}], read, [])
    assert problem == "" and files == [{"path": "index.md", "content": "# A\n\ndue\n"}]
    files, problem = apply_edits([{"path": "x.css", "old": "red", "new": "blue"}], read,
                                 [{"path": "x.css", "content": "a{color:red}"}])
    assert problem == "" and files == [{"path": "x.css", "content": "a{color:blue}"}]
    assert apply_edits([], read, [])[1] and apply_edits([{"old": "x"}], read, [])[1]
