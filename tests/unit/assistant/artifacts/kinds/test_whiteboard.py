"""The whiteboard kind: board.json cleaned (types, numbers, colours, text), the editor page, the svg export drawn from
the board (fitted to the drawing, text escaped) and the png through CarlEgid's rasterizer."""

from __future__ import annotations

import json

from engine.assistant.artifacts import kinds
from engine.assistant.artifacts.kinds import svg as svg_kind
from engine.assistant.artifacts.kinds.whiteboard import KIND, board_svg, load
from tests.support.kind_pages import whole

BOARD = {"background": "grid", "items": [
    {"id": "n1", "type": "note", "x": 10, "y": 20, "w": 200, "h": 120, "text": "<b>Ideas</b>\nsecond", "color": "#fde68a"},
    {"id": "r1", "type": "rect", "x": 300, "y": 40, "w": 100, "h": 60, "color": "#ae5630", "width": 3},
    {"id": "a1", "type": "arrow", "points": [[220, 80], [295, 70]], "color": "#2a2520"},
    {"id": "p1", "type": "pen", "points": [[0, 300], [20, 310], [40, 290]], "width": 4, "color": "red"},
    {"id": "t1", "type": "text", "x": 50, "y": 200, "text": "Hello", "size": 30},
    {"type": "bogus", "x": 1}, {"type": "rect", "x": "nan", "y": 1e99, "color": "url(javascript:x)", "fill": "<x>"}]}
SOURCE = {"board.json": json.dumps(BOARD)}
VALID = {"board.json": json.dumps({**BOARD, "items": [item for item in BOARD["items"] if item["type"] != "bogus"]})}


def test_validate():
    assert KIND.validate({"board.json": json.dumps({"items": []})}) == []
    assert "board.json" in KIND.validate({})[0]
    assert KIND.validate(SOURCE) == []                                  # the unknown item is dropped, not refused
    assert KIND.validate({"board.json": "[1"}) == ["board.json line 1 column 3: Expecting ',' delimiter"]


def test_load_cleans_every_item():
    board = load(SOURCE)
    assert board["background"] == "grid" and [item["type"] for item in board["items"]] == [
        "note", "rect", "arrow", "pen", "text", "rect"]
    odd = board["items"][-1]
    assert odd["x"] == 0 and odd["y"] == 1_000_000 and odd["color"] == "#2a2520" and odd["fill"] == "none"
    assert board["items"][2]["points"] == [[220, 80], [295, 70]] and board["items"][4]["size"] == 30


def test_page_is_the_editor(parse_html):
    files = kinds.render("whiteboard", VALID, "Plan")
    assert json.loads(files["board.json"]) == load(VALID)                       # cleaned (ids, widths...)
    parsed = parse_html(whole(files))                                      # its kind code inline
    html = whole(files)
    code = [script for script in parsed.scripts if not script.startswith("{")]
    assert parsed.self_contained() and len(code) == 1 and "CarlEgidOffice" in code[0] and "board-svg" in code[0]
    assert "&lt;b&gt;Ideas&lt;/b&gt;" in html and "<b>Ideas" not in html.split("</main>")[0]   # the static drawing
    assert 'class="board bg-grid"' in html


def test_svg_export_fits_the_drawing_and_escapes_text(parse_html):
    result = kinds.export("whiteboard", "svg", SOURCE, "Plan")
    assert result.ok and result.media_type == "image/svg+xml"
    text = result.content.decode()
    assert text.startswith('<svg xmlns="http://www.w3.org/2000/svg"') and "&lt;b&gt;Ideas" in text
    assert "<path" in text and "<line" in text and "<ellipse" not in text and "javascript" not in text
    safe, removed = svg_kind.sanitize(text)                      # nothing for the sanitiser to take away
    assert removed == 0 and "<rect" in safe
    small = board_svg({"items": [{"id": "x", "type": "rect", "x": 0, "y": 0, "w": 100, "h": 50, "color": "#000",
                                  "width": 2, "fill": "none"}]})
    assert 'viewBox="-40 -40 180 130"' in small


def test_png_export():
    result = kinds.export("whiteboard", "png", SOURCE, "Plan")
    assert result.ok, result.message
    assert result.filename == "Plan.png" and result.content.startswith(b"\x89PNG")


def test_blank_and_empty_board():
    blank = KIND.blank("x")
    assert KIND.validate(blank) == [] and load(blank) == {"items": [], "background": "dots"}
    assert 'viewBox="-40 -40 880 580"' in kinds.export("whiteboard", "svg", blank).content.decode()


# ----- the simple list a small local model writes ----------------------------------------------------------------

SIMPLE = """```text
title: Lancio primavera
note: Comprare il dominio
note pink: Rischi: budget stretto
box: Sito
box: Lancio
arrow: Sito -> Lancio
arrow: Lancio -> Stampa
- un'idea in elenco
cerchio: Obiettivo
linea: #1 -- #2
questa riga non segue lo schema
```"""


def test_board_text_is_laid_out_and_folded():
    files, removed = kinds.render_parts("whiteboard", {"board.txt": SIMPLE}, "Lancio")
    board = json.loads(files["board.json"])
    types = [item["type"] for item in board["items"]]
    assert removed == ["board.txt"] and "board.txt" not in files
    assert types.count("note") == 5 and types.count("rect") == 2 and types.count("ellipse") == 1
    assert types.count("arrow") == 2 and types.count("line") == 1
    texts = [" ".join(item["text"].split()) for item in board["items"] if "text" in item]     # notes wrap
    assert "Lancio primavera" in texts and "Stampa" in texts and "questa riga non segue lo schema" in texts
    pink = next(item for item in board["items"] if " ".join(item.get("text", "").split()) == "Rischi: budget stretto")
    assert pink["color"] == "#fbcfe8"
    boxes = [item for item in board["items"] if item["type"] == "rect"]
    arrow = next(item for item in board["items"] if item["type"] == "arrow")
    assert boxes[0]["x"] + boxes[0]["w"] <= arrow["points"][0][0] < boxes[1]["x"]          # from edge to edge
    assert KIND.validate({"board.txt": SIMPLE}) == []


def test_board_text_written_into_board_json():
    files = kinds.render("whiteboard", {"board.json": "note: one\nnote: two\narrow: one -> two"})
    assert [item["type"] for item in json.loads(files["board.json"])["items"]] == ["note", "note", "arrow"]
    fenced = '```json\n{"items": [{"type": "note", "x": 0, "y": 0, "text": "hi",},], // a note\n}\n```'
    assert json.loads(kinds.render("whiteboard", {"board.json": fenced})["board.json"])["items"][0]["text"] == "hi"
