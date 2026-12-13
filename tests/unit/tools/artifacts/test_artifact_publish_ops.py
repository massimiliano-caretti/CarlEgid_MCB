"""
artifact_publish with kind-aware ops (engine/tools/artifacts/publish_ops.py): a deck, a sheet, a document, a board and
a dashboard changed by number on the current version, a wrong op publishing nothing with its one-line reason, ops
refused on a create and on a kind without them; the open artifact's note shows each kind's numbered state and the ops
(chat_turn.state_note); the change written in the answer instead of a call is published by edit_fallback.py.
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest

from engine.assistant.artifacts import chat_turn, edit_fallback
from engine.assistant.artifacts.kinds import slides_model, sheet_model
from engine.assistant.artifacts.store import ArtifactStore
from engine.storage.database import Database
from engine.tools.artifacts.artifact_publish import ArtifactPublishTool
from engine.tools.framework.base import ToolContext

DECK = "# Bike\nIntro\n\n---\n\n# Health\n- a\n\n---\n\n# Money\n- b\n"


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


def make(svc, kind, content):
    result = run(svc, {"kind": kind, "title": "T", "content": content})
    assert result.ok, result.output
    return result.cards[0]["id"]


def source(svc, artifact_id, path):
    from engine.assistant.artifacts.service import artifact_service
    return artifact_service(svc).read(artifact_id, "u1", path=path)["content"]


def test_slides_ops_publish_a_new_version(svc):
    aid = make(svc, "slides", DECK)
    result = run(svc, {"artifact_id": aid, "base_version": 1, "ops": [{"op": "add", "at": 3, "text": "# Costs\n- c"},
                                                                     {"op": "theme", "text": "dark"}]})
    assert result.ok and "version 2" in result.output
    deck = slides_model.read({"slides.md": source(svc, aid, "slides.md")})
    assert [s.text("title") for s in deck.slides] == ["Bike", "Health", "Money", "Costs"] and deck.theme == "dark"


def test_a_wrong_op_publishes_nothing(svc):
    aid = make(svc, "slides", DECK)
    result = run(svc, {"artifact_id": aid, "ops": [{"op": "delete", "at": 7}]})
    assert not result.ok and "op 1 (delete): there is no slide 7 (the deck has 3). Nothing was published." in result.output
    from engine.assistant.artifacts.service import artifact_service
    assert artifact_service(svc).get(aid, "u1")["current_version"] == 1
    assert not run(svc, {"kind": "slides", "title": "x", "ops": [{"op": "delete", "at": 1}]}).ok      # create: refused
    react = make(svc, "react", "export default function App() { return <p>hi</p>; }")
    refused = run(svc, {"artifact_id": react, "ops": [{"op": "delete", "at": 1}]})
    assert not refused.ok and "give at = the name of the function" in refused.output      # targeted ops: by name


def test_cells_keep_the_book_and_its_formatting(svc):
    aid = make(svc, "spreadsheet", "Item,Price\nBread,2\nMilk,1.5\n")
    result = run(svc, {"artifact_id": aid, "cells": {"C1": "Total", "C2": "=B2*2"}, "ops": [{"op": "add_row", "text": "Eggs,3"}]})
    assert result.ok, result.output
    book = sheet_model.load(source(svc, aid, "sheet.json"))
    cells = book["sheets"][0]["cells"]
    assert cells["C2"]["f"] == "=B2*2" and cells["A4"]["v"] == "Eggs" and cells["A1"].get("b") is True


def test_board_and_dashboard_ops(svc):
    board = make(svc, "whiteboard", "note: One\nnote: Two\narrow: One -> Two\n")
    assert run(svc, {"artifact_id": board, "ops": [{"op": "add", "text": "note: Three\narrow: Two -> Three"}]}).ok
    texts = [item.get("text") for item in json.loads(source(svc, board, "board.json"))["items"] if item.get("text")]
    assert texts == ["One", "Two", "Three"]
    dash = make(svc, "dashboard", "month,sales\njan,1\nfeb,2\n")
    assert run(svc, {"artifact_id": dash, "ops": [{"op": "add", "text": "line x=month y=sales"}, {"op": "add_row", "text": "mar,3"}]}).ok
    spec = json.loads(source(svc, dash, "dashboard.json"))
    assert [chart["type"] for chart in spec["charts"]] == ["bar", "line"] and source(svc, dash, "data.csv").endswith("mar,3\n")


def _request(artifact_id, message=""):
    return SimpleNamespace(artifact_id=artifact_id, user_id="u1", restricted=False, remote=False,
                           artifact_selection=None, artifact_action=None, message=message)


@pytest.mark.parametrize("kind, content, seen", [
    ("slides", DECK, "--- Slide 2 [content]"), ("spreadsheet", "A,B\n1,2\n", "row 2: A2=1 | B2=2"),
    ("whiteboard", "note: One\n", "#1 note"), ("dashboard", "m,s\njan,1\n", "Chart 1: bar"),
])
def test_the_note_shows_the_numbered_state_and_the_ops(svc, kind, content, seen):
    aid = make(svc, kind, content)
    context = chat_turn.for_turn(svc, _request(aid))
    note = chat_turn.turn_note(context)
    assert context["state"] is True and seen in note and '"op":' in note and f'artifact_id="{aid}"' in note
    assert "Do the change now" in note and len(note) <= chat_turn.MAX_NOTE_CHARS


def test_a_document_shows_its_raw_markdown_with_edits_and_the_section_ops_as_an_option(svc):
    aid = make(svc, "document", "# T\n\n## One\n\nx\n")
    context = chat_turn.for_turn(svc, _request(aid))
    note = chat_turn.turn_note(context)
    assert "state" not in context and "# T\n\n## One" in note and "edits=[" in note and "Or by section: ops=" in note
    assert chat_turn.withholds(context)                         # the file and code rivals stay out as for the others


def test_ops_and_sources_written_in_the_answer():
    assert edit_fallback.ops_in('Ecco:\n```json\n{"ops": [{"op": "delete", "at": 2}]}\n```') == {"ops": [{"op": "delete", "at": 2}]}
    assert edit_fallback.ops_in('[{"op": "theme", "text": "dark"}]') == {"ops": [{"op": "theme", "text": "dark"}]}
    assert edit_fallback.ops_in("Fatto! Ho cambiato il tema.") is None
    doc = "# Plan\n\n## One\n\nx\n\n## Two\n\ny\n"
    assert edit_fallback.source_in("```markdown\n# Plan\n\n## One\n\nnew\n\n## Two\n\ny\n```", "document", doc)["path"] == "index.md"
    assert edit_fallback.source_in("```markdown\n# Other\n\nsomething else\n```", "document", doc) is None
    assert edit_fallback.source_in("```csv\nItem,Price\nBread,3\n```", "spreadsheet", "Item,Price\nBread,2\n")["path"] == "sheet.csv"
    assert edit_fallback.source_in("```csv\nX,Y\n1,2\n```", "spreadsheet", "Item,Price\nBread,2\n") is None


def test_the_fallback_publishes_the_ops_of_the_answer(svc):
    aid = make(svc, "slides", DECK)
    context = chat_turn.for_turn(svc, _request(aid))
    saved = []
    conversations = SimpleNamespace(list_messages=lambda _id: [{"id": "m1", "role": "assistant"}],
                                    append_text=lambda *a: saved.append(a), append_attachment=lambda *a: saved.append(a))
    services = SimpleNamespace(**vars(svc), conversations=conversations)
    events = []

    async def emit(event):
        events.append(event)

    loop = SimpleNamespace(artifact_intent={"artifact_id": aid, "kind": "slides", "version": 1}, tool_log=[],
                           closed_by_system=False, trace=SimpleNamespace(event=lambda *a, **k: None))
    turn = SimpleNamespace(loop=loop, request=SimpleNamespace(user_id="u1", restricted=False, language="it"),
                           final_text='```json\n{"ops": [{"op": "delete", "at": 3}]}\n```', artifact_context=context,
                           tool_context=SimpleNamespace(language="it"), conversation_id="c" * 32, emit=emit,
                           user_text="elimina la slide 3")
    text = asyncio.run(edit_fallback.after_loop(services, turn))
    deck = slides_model.read({"slides.md": source(svc, aid, "slides.md")})
    assert [s.text("title") for s in deck.slides] == ["Bike", "Health"] and len(saved) == 2 and events
    assert text.startswith("```json")
    loop.tool_log = [("artifact_publish", True)]                 # published by the model: nothing more
    assert asyncio.run(edit_fallback.after_loop(services, turn)) == turn.final_text


def test_a_state_turn_offers_publish_without_the_file_and_code_rivals():
    tools = [SimpleNamespace(name=name) for name in ("web_search", "read_file", "run_python", "create_document",
                                                     "artifact_read", "generate_image")]
    services = SimpleNamespace(tools=SimpleNamespace(get=lambda name: SimpleNamespace(name=name)))
    names = [tool.name for tool in chat_turn.with_tools(services, tools, {"id": "x", "state": True, "kind": "slides",
                                                                         "source": "Theme: warm. 2 slides:"})]
    assert names == ["web_search", "artifact_publish"]
    kept = [tool.name for tool in chat_turn.with_tools(services, tools, {"id": "x", "kind": "react"})]
    assert "read_file" in kept and "artifact_read" in kept


def test_ops_given_as_edits_and_empty_edits_are_sorted(svc):
    aid = make(svc, "spreadsheet", "Item,Price\nBread,2\n")
    result = run(svc, {"artifact_id": aid, "edits": [{"op": "insert_column", "at": 2}, {"old": "", "new": ""}],
                       "cells": {"B1": "Qty"}})
    assert result.ok, result.output
    cells = sheet_model.load(source(svc, aid, "sheet.json"))["sheets"][0]["cells"]
    assert cells["B1"]["v"] == "Qty" and cells["C2"]["v"] == 2


def test_slides_lenient_layout_ops_moves_and_view_edits(svc):
    aid = make(svc, "slides", DECK)
    assert run(svc, {"artifact_id": aid, "ops": [{"at": 2, "layout": "two-column", "text": "# Health\n<!-- sinistra -->\n- bike\n"
                                                                                         "<!-- destra -->\n- car"}]}).ok
    deck = slides_model.read({"slides.md": source(svc, aid, "slides.md")})
    assert deck.slides[1].layout == "two-column" and deck.slides[1].text("right") == "- car"
    assert run(svc, {"artifact_id": aid, "ops": [{"op": "move", "at": 3, "after": 1}]}).ok
    assert [s.text("title") for s in slides_model.read({"slides.md": source(svc, aid, "slides.md")}).slides] == ["Bike", "Money", "Health"]
    viewed = "<!-- layout: content -->\n# Money\n\n- b"                 # copied from the note's slide view
    result = run(svc, {"artifact_id": aid, "edits": [{"old": viewed, "new": "# Money\n\n- saved"}]})
    assert result.ok, result.output
    assert slides_model.read({"slides.md": source(svc, aid, "slides.md")}).slides[1].text("body") == "- saved"


def test_ops_that_change_nothing_are_refused(svc):
    aid = make(svc, "spreadsheet", "Item,Price\nBread,2\n")
    result = run(svc, {"artifact_id": aid, "ops": [{"op": "insert_column", "at": "C"}]})
    assert not result.ok and "change nothing" in result.output
    deck = make(svc, "slides", DECK)
    assert not run(svc, {"artifact_id": deck, "ops": [{"op": "theme", "text": "warm"}]}).ok
    assert run(svc, {"artifact_id": deck, "ops": [{"op": "theme", "text": "dark"}]}).ok


def test_a_chart_of_columns_not_side_by_side_draws_only_the_asked_ones(svc):
    from engine.assistant.artifacts.kinds import sheet_extras
    aid = make(svc, "spreadsheet", "Item,Price,Qty\nBread,2,3\nMilk,1,2\n")
    done = run(svc, {"artifact_id": aid, "ops": [{"op": "chart", "type": "line", "range": "A1:C3", "series": ["C", "Z"]}]})
    assert done.ok, done.output
    chart = sheet_model.load(source(svc, aid, "sheet.json"))["sheets"][0]["charts"][0]
    assert chart["range"] == "A1:C3" and chart["series"] == ["C"]
    assert sheet_extras.chart_series("B, c", sheet_extras.parse_range("A1:C3")) == ["B", "C"]
    assert sheet_extras.chart_series(["A"], sheet_extras.parse_range("A1:C3")) == []      # the names column is no series


def test_the_xlsx_export_draws_only_the_chart_series():
    pytest.importorskip("openpyxl")
    import io
    import openpyxl
    from engine.assistant.artifacts.kinds import sheet_xlsx
    book = sheet_model.load_value(sheet_model.from_csv("Item,Price,Qty\nBread,2,3\nMilk,1,2\n"))
    book["sheets"][0]["charts"] = [{"type": "bar", "range": "A1:C3", "series": ["C"], "w": 480, "h": 300}]
    charts = openpyxl.load_workbook(io.BytesIO(sheet_xlsx.book_to_xlsx(sheet_model.load_value(book)))).active._charts
    assert len(charts) == 1 and len(charts[0].series) == 1
