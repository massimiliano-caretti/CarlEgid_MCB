"""
The kind-aware edit operations of artifact_publish (engine/assistant/artifacts/edits): each op of slides, spreadsheet,
document, whiteboard and dashboard changes what it names and nothing else; numbers name the state BEFORE the call;
a wrong op is refused with one short line naming the op and what exists; the numbered views the turn note shows.
"""

from __future__ import annotations

import json

import pytest

from engine.assistant.artifacts import edits
from engine.assistant.artifacts.edits import Problem, board_ops, dash_ops, doc_ops, sheet_ops
from engine.assistant.artifacts.kinds import board_text, dashboard_hints, sheet_model, slides_model, whiteboard

DECK = "# Bike in town\nMove better\n\n---\n\n# Health\n- Exercise\n\n---\n\n# Savings\n- No fuel\n\n---\n\n# Planet\n- Clean air\n"
SHEET = "Product,Price,Qty\nBread,2,3\nMilk,1.5,2\nEggs,3,1\n"
DOC = "# Plants\n\nIntro text.\n\n## Light\n\nIndirect light.\n\n### Winter\n\nNear the glass.\n\n## Water\n\nWhen dry.\n\n## Soil\n\nLight soil.\n"
BOARD = "title: Move\nnote: Boxes\nnote: Pack\nnote: Truck\narrow: Boxes -> Pack\narrow: Pack -> Truck\n"


def _apply(kind, files, ops, cells=None):
    return {item["path"]: item["content"] for item in edits.apply(kind, files, edits.ops_from({"ops": ops}), cells)}


def _titles(text):
    return [slide.text("title") for slide in slides_model.read({"slides.md": text}).slides]


# ----- slides --------------------------------------------------------------------------------------------------

def test_slides_ops_use_the_numbers_of_the_deck_read():
    out = _apply("slides", {"slides.md": DECK}, [
        {"op": "add", "at": 3, "text": "# Costs\n- 300 euro"}, {"op": "delete", "at": 2}, {"op": "move", "at": 4, "to": 2}])
    assert _titles(out["slides.md"]) == ["Bike in town", "Planet", "Savings", "Costs"]


def test_slides_two_column_theme_notes_rename_layout():
    out = _apply("slides", {"slides.md": DECK}, [
        {"op": "replace", "n": 2, "markdown": "<!-- layout: two-column -->\n# Bike vs car\n- light\n<!-- column -->\n- heavy"},
        {"op": "theme", "text": "scuro"}, {"op": "notes", "at": "slide 3", "text": "Say the numbers"},
        {"op": "rename", "at": 4, "text": "Our planet"}, {"op": "layout", "at": 1, "text": "section"}])
    deck = slides_model.read(out)
    assert deck.theme == "dark" and [s.layout for s in deck.slides] == ["section", "two-column", "content", "content"]
    assert deck.slides[1].text("left") == "- light" and deck.slides[1].text("right") == "- heavy"
    assert deck.slides[2].notes == "Say the numbers" and deck.slides[3].text("title") == "Our planet"
    assert deck.slides[2].text("body") == "- No fuel"                                    # untouched


def test_slides_column_markers_a_small_model_writes():
    out = _apply("slides", {"slides.md": DECK}, [{"op": "replace", "at": 2, "text": "<!-- layout: two-column -->\n# Vs\n"
                                                  "<!-- left column -->\n- bike\n<!-- right column -->\n- car"}])
    slide = slides_model.read(out).slides[1]
    assert slide.layout == "two-column" and slide.text("left") == "- bike" and slide.text("right") == "- car"


def test_slides_aliases_and_json_decks():
    found = edits.ops_from({"slides": [{"op": "remove", "slide": 1}], "theme": "academic"})
    assert [item["op"] for item in found] == ["delete", "theme"]
    source = {"slides.json": json.dumps({"title": "T", "slides": [{"title": "A", "body": "x"}, {"title": "B"}]})}
    out = _apply("slides", source, [{"op": "delete", "at": 2}])
    assert list(out) == ["slides.json"] and [s["title"] for s in json.loads(out["slides.json"])["slides"]] == ["A"]


@pytest.mark.parametrize("ops, words", [
    ([{"op": "delete", "at": 9}], "op 1 (delete): there is no slide 9 (the deck has 4)"),
    ([{"op": "delete", "at": 2}, {"op": "replace", "at": 2, "text": "# X"}], "it was deleted in this call"),
    ([{"op": "theme", "text": "neon"}], "the themes are warm, dark"),
    ([{"op": "add", "at": 1}], "op 1 (add): give the new slide's Markdown"),
    ([{"op": "explode"}], "a deck takes add, replace"),
    ([{"op": "move", "at": 2, "to": 2}], "slide 2 is already at position 2"),
    ([{"op": "delete", "at": "1,2,3,4"}], "at least one slide"),
])
def test_slides_problems_are_one_short_line(ops, words):
    with pytest.raises(Problem) as found:
        _apply("slides", {"slides.md": DECK}, ops)
    assert words in str(found.value) and "\n" not in str(found.value) and len(str(found.value)) < 200


def test_slides_view_numbers_every_slide_with_its_layout():
    text = edits.view("slides", {"slides.md": DECK})
    assert text.startswith("Theme: warm. 4 slides:") and "--- Slide 2 [content]" in text and "# Planet" in text
    big = "\n\n---\n\n".join(f"# Slide {n}\n" + "word " * 200 for n in range(40))
    cut = edits.view("slides", {"slides.md": big}, limit=3000)
    assert len(cut) < 3600 and "Not shown (artifact_read for their text)" in cut and "39." in cut


# ----- spreadsheet ---------------------------------------------------------------------------------------------

def _book(text=SHEET):
    return json.dumps(sheet_model.from_csv(text))


def _grid(content):
    book = sheet_model.load(content)
    return [[(c or {}).get("f") or sheet_model.shown(c) for c in row] for row in sheet_model.grid(book["sheets"][0])]


def test_cells_set_values_and_formulas_keeping_the_style():
    number = _apply("spreadsheet", {"sheet.json": _book()}, [], {"B3": "=1.80"})
    assert sheet_model.load(number["sheet.json"])["sheets"][0]["cells"]["B3"] == {"v": 1.8}
    out = _apply("spreadsheet", {"sheet.json": _book()}, [], {"D1": "Total", "D2": "=B2*C2", "B3": "1,80", "A4": None})
    grid = _grid(out["sheet.json"])
    assert grid[0] == ["Product", "Price", "Qty", "Total"] and grid[1][3] == "=B2*C2" and grid[2][1] == "1.8"
    assert grid[3][0] == "" and sheet_model.load(out["sheet.json"])["sheets"][0]["cells"]["A1"].get("b") is True


def test_rows_and_columns_move_formulas_charts_and_cut_references():
    start = _apply("spreadsheet", {"sheet.json": _book()}, [{"op": "chart", "type": "barre", "range": "A1:B4"}],
                   {"D2": "=B2*C2", "E5": "=SUM(C2:C4)"})
    out = _apply("spreadsheet", start, [{"op": "insert_row", "at": 2, "text": "Coffee,4,2"}])
    grid = _grid(out["sheet.json"])
    assert grid[1][:3] == ["Coffee", "4", "2"] and grid[2][3] == "=B3*C3" and grid[5][4] == "=SUM(C3:C5)"
    assert sheet_model.load(out["sheet.json"])["sheets"][0]["charts"][0]["range"] == "A1:B5"
    gone = _apply("spreadsheet", out, [{"op": "delete_row", "at": 3}, {"op": "delete_column", "at": "B"}])
    grid = _grid(gone["sheet.json"])
    assert grid[1][:2] == ["Coffee", "2"] and grid[4][3] == "=SUM(B3:B4)"


def test_shift_formula_keeps_quotes_dollars_and_other_sheets():
    assert sheet_ops.shift_formula('=$B$2+"B2"&Sheet2!B2+LOG10(B3)', "row", 1, 1) == '=$B$3+"B2"&Sheet2!B2+LOG10(B4)'
    assert sheet_ops.shift_formula("=A2+A3", "row", 1, -1) == "=#REF!+A2"
    assert sheet_ops.shift_formula("=SUM(A2:A3)", "row", 1, -1) == "=SUM(A2:A2)"


def test_add_row_format_and_problems():
    out = _apply("spreadsheet", {"sheet.json": _book()}, [{"op": "add_row", "text": "Coffee;4;2"},
                                                          {"op": "format", "at": "B2:B5", "text": "currency"}])
    cells = sheet_model.load(out["sheet.json"])["sheets"][0]["cells"]
    assert _grid(out["sheet.json"])[4][:3] == ["Coffee", "4", "2"] and cells["B5"]["fmt"] == "currency"
    for ops, cells_given, words in (([{"op": "set", "at": "Z0", "text": "1"}], None, "'Z0' is not a cell"),
                                    ([{"op": "delete_row"}], None, "give at = a row number"),
                                    ([{"op": "chart", "type": "radar", "range": "A1:B2"}], None, "chart types are"),
                                    ([{"op": "set", "at": "B2", "text": "1", "sheet": "Nope"}], None, "there is no sheet 'Nope'"),
                                    ([], {"Q": 1}, "'Q' is not a cell")):
        with pytest.raises(Problem) as found:
            _apply("spreadsheet", {"sheet.json": _book()}, ops, cells_given)
        assert words in str(found.value)


def test_sheet_view_has_letters_and_row_numbers():
    text = edits.view("spreadsheet", {"sheet.json": _book()})
    assert "row 3: A3=Milk | B3=1.5 | C3=2" in text and 'Sheets: "Sheet1" (shown)' in text
    big = edits.view("spreadsheet", {"sheet.json": _book("A,B\n" + "1,2\n" * 300)})
    assert "row | A | B" in big and "\n3 | 1 | 2" in big


# ----- document ------------------------------------------------------------------------------------------------

def _headings(text):
    return [section.heading for section in doc_ops.sections(text) if section.level]


def test_document_sections_by_heading_or_number():
    out = _apply("document", {"index.md": DOC}, [
        {"op": "add", "at": "Water", "text": "## Feeding\n\nMonthly."}, {"op": "delete", "at": "Soil"},
        {"op": "rename", "at": 1, "text": "House plants"}, {"op": "replace", "heading": "## Light", "text": "Less light."}])
    text = out["index.md"]
    assert _headings(text) == ["House plants", "Light", "Water", "Feeding"]
    assert "## Light\n\nLess light." in text and "Winter" not in text and "When dry." in text and "Intro text." in text


def test_document_add_under_title_and_move():
    out = _apply("document", {"index.md": DOC}, [{"op": "add", "at": 1, "text": "## Contents\n- Light\n- Water"},
                                                 {"op": "move", "at": "Soil", "to": 1}])
    assert _headings(out["index.md"]) == ["Plants", "Contents", "Soil", "Light", "Winter", "Water"]


def test_document_problems_and_view():
    with pytest.raises(Problem) as found:
        _apply("document", {"index.md": DOC}, [{"op": "delete", "at": "Fertiliser"}])
    assert "no section is 'Fertiliser'" in str(found.value) and '"Light"' in str(found.value)
    with pytest.raises(Problem):
        _apply("document", {"index.md": DOC}, [{"op": "delete", "at": 9}])
    view = edits.view("document", {"index.md": DOC})
    assert view.startswith("Sections:\n1. # Plants") and "3. ### Winter" in view and "The document:" in view
    assert edits.view("document", {"index.md": "no headings at all"}) == ""


# ----- whiteboard ----------------------------------------------------------------------------------------------

def _board():
    board, _ = board_text.parse(BOARD)
    return json.dumps(whiteboard._clean(board))


def test_board_add_delete_recolour_rename():
    out = _apply("whiteboard", {"board.json": _board()}, [
        {"op": "add", "text": "note: Clean\narrow: Truck -> Clean\nbox: Budget\narrow: Budget -> Boxes"},
        {"op": "color", "at": "Truck", "text": "rosa"}, {"op": "delete", "at": "Pack"},
        {"op": "replace", "at": "#1", "text": "Move in March"}])
    things, links = board_ops.things(whiteboard.load(out))
    labels = [thing["label"] for thing in things]
    assert labels == ["Move in March", "Boxes", "Truck", "Clean", "Budget"]
    assert things[2]["item"]["color"] == board_text.NOTE_COLOURS["pink"]
    ends = sorted((labels[link["start"]], labels[link["end"]]) for link in links)
    assert ends == [("Budget", "Boxes"), ("Truck", "Clean")]          # Pack's arrows went with it


def test_board_replace_with_the_view_line_copied():
    out = _apply("whiteboard", {"board.json": _board()}, [{"op": "replace", "at": "#1", "text": "#1 title: Move in March"}])
    assert board_ops.things(whiteboard.load(out))[0][0]["label"] == "Move in March"


def test_board_add_of_the_whole_view_draws_only_the_new_note():
    view = edits.view("whiteboard", {"board.json": _board()}).splitlines()[1:]
    out = _apply("whiteboard", {"board.json": _board()}, [{"op": "add", "text": "\n".join([*view[:4], "note: Clean"])}])
    labels = [thing["label"] for thing in board_ops.things(whiteboard.load(out))[0]]
    assert labels.count("Boxes") == 1 and labels[-1] == "Clean"
    board, _ = board_text.parse("4 things, 2 arrows / lines:\n#1 title: Move\n#2 note yellow: Boxes")
    assert [item.get("text") for item in board["items"]] == ["Move", "Boxes"]


def test_board_kind_of_thing_as_the_op():
    out = _apply("whiteboard", {"board.json": _board()}, [{"op": "box", "text": "Budget"},
                                                          {"op": "arrow", "text": "Budget -> Boxes"}])
    things, links = board_ops.things(whiteboard.load(out))
    assert [t["kind"] for t in things][-1] == "box" and things[-1]["label"] == "Budget" and len(links) == 3


def test_board_problems_and_view():
    view = edits.view("whiteboard", {"board.json": _board()})
    assert "#1 title: Move" in view and "#2 note yellow: Boxes" in view and "arrow: #2 -> #3" in view
    for ops, words in (([{"op": "delete", "at": "#9"}], "there is no #9"),
                       ([{"op": "color", "at": "Boxes", "text": "plaid"}], "the colours are"),
                       ([{"op": "add", "text": "arrow: Boxes -> Nowhere"}], "there is no 'Nowhere' to link")):
        with pytest.raises(Problem) as found:
            _apply("whiteboard", {"board.json": _board()}, ops)
        assert words in str(found.value)


# ----- dashboard -----------------------------------------------------------------------------------------------

def _dash():
    work, _, _ = dashboard_hints.normalize({"data.csv": "month,sales,costs\njan,10,7\nfeb,12,8\n",
                                            "dashboard.txt": "chart: bar x=month y=sales"})
    return {path: value.decode() if isinstance(value, bytes) else value for path, value in work.items()}


def test_dashboard_charts_and_data():
    files = _dash()
    out = _apply("dashboard", files, [{"op": "add", "text": "chart: line x=month y=costs"},
                                      {"op": "replace", "at": 1, "text": "bar x=month y=sales,costs"},
                                      {"op": "add", "text": "kpi y=sales agg=sum"}, {"op": "add_row", "text": "mar,15,9"},
                                      {"op": "rename", "text": "Shop"}], {"C2": 6})
    spec = json.loads(out["dashboard.json"])
    assert [chart["type"] for chart in spec["charts"]] == ["bar", "line", "kpi"] and spec["title"] == "Shop"
    assert spec["charts"][0]["y"] == ["sales", "costs"] and spec["charts"][2]["agg"] == "sum"
    assert out["data.csv"] == "month,sales,costs\njan,10,6\nfeb,12,8\nmar,15,9\n"
    deleted = _apply("dashboard", {**files, **out}, [{"op": "delete", "at": "chart 2"}, {"op": "delete_row", "at": 2}])
    assert len(json.loads(deleted["dashboard.json"])["charts"]) == 2 and "jan" not in deleted["data.csv"]


def test_dashboard_problems_and_view():
    view = dash_ops.view(_dash())
    assert "Chart 1: bar x=month y=sales" in view and "row | A | B | C" in view and "2 | jan | 10 | 7" in view
    for ops, words in (([{"op": "delete", "at": 5}], "there is no chart 5"), ([{"op": "delete_row", "at": 1}], "row 1 is the header"),
                       ([{"op": "delete", "at": 1}], "at least one chart")):
        with pytest.raises(Problem) as found:
            _apply("dashboard", _dash(), ops)
        assert words in str(found.value)


# ----- dispatch ------------------------------------------------------------------------------------------------

def test_dispatch_paths_wanted_and_other_kinds():
    assert edits.source_paths("slides", ["index.html", "slides.md"]) == ["slides.md"]
    assert edits.source_paths("dashboard", ["index.html", "dashboard.json", "data.csv"]) == ["dashboard.json", "data.csv"]
    assert edits.source_paths("react", ["App.jsx"]) == ["App.jsx"] and edits.view("react", {"App.jsx": "x"}) == ""
    assert edits.wanted({"ops": [{"op": "delete"}]}) and edits.wanted({"cells": {"A1": 1}}) and not edits.wanted({"content": "x"})
    with pytest.raises(Problem) as found:
        edits.apply("react", {}, [{"op": "delete"}])
    assert "use edits" in str(found.value)
    with pytest.raises(Problem):
        edits.apply("document", {"index.md": DOC}, [], {"A1": 1})
    with pytest.raises(Problem):
        edits.ops_from({"ops": "delete slide 2"})
    assert edits.cells_of({"cells": [{"cell": "B2", "value": 3}, ["C2", 4]]}) == {"B2": 3, "C2": 4}
    assert all(kind in edits.HOWTO for kind in edits.KINDS)
