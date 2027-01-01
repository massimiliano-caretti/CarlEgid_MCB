"""The whiteboard's pictures and attached arrows in board.json (whiteboard.py, image_refs.py): only an asset of the
AppliCE or a data: PNG / JPEG / GIF / WebP is kept, an arrow's ends name existing items, and the svg / pdf / html
exports carry the pictures inside (an asset's bytes, given to the export as _assets/<id>, become a data: address)."""

from __future__ import annotations

import base64
import json

from engine.assistant.artifacts import kinds
from engine.assistant.artifacts.kinds import image_refs, whiteboard
from engine.assistant.artifacts.kinds.base import ExportResult
from engine.assistant.artifacts.service import EXPORT_ASSET_FORMATS
from tests.support.kind_pages import whole

PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAIAAAACCAYAAABytg0kAAAAFklEQVR4nGP8z8Dwn4GBgYGJAQoAAB0YAgF2ZhVuAAAAAElFTkSuQmCC")
DATA = "data:image/png;base64," + base64.b64encode(PNG).decode()
ASSET = "/a/board1/_assets/pic1"
BOARD = {"items": [
    {"id": "a", "type": "rect", "x": 0, "y": 0, "w": 100, "h": 60},
    {"id": "p1", "type": "image", "x": 200, "y": 0, "w": 80, "h": 80, "src": ASSET},
    {"id": "p2", "type": "image", "x": 300, "y": 0, "w": 80, "h": 80, "src": DATA},
    {"id": "bad1", "type": "image", "x": 0, "y": 0, "w": 9, "h": 9, "src": "https://example.org/x.png"},
    {"id": "bad2", "type": "image", "x": 0, "y": 0, "w": 9, "h": 9, "src": "data:image/svg+xml;base64,PHN2Zz4="},
    {"id": "bad3", "type": "image", "x": 0, "y": 0, "w": 9, "h": 9, "src": "/a/board1/_assets/../../secret"},
    {"id": "arrow", "type": "arrow", "points": [[100, 30], [200, 40]], "from": "a", "to": "p1"},
    {"id": "loose", "type": "line", "points": [[0, 0], [9, 9]], "from": "gone", "to": "loose"}]}
SOURCE = {"board.json": json.dumps(BOARD)}


def test_only_safe_pictures_and_real_ends_are_kept():
    items = {item["id"]: item for item in whiteboard.load(SOURCE)["items"]}
    assert set(items) == {"a", "p1", "p2", "arrow", "loose"}
    assert items["p1"]["src"] == ASSET and items["p2"]["src"] == DATA
    assert (items["arrow"]["from"], items["arrow"]["to"]) == ("a", "p1")
    assert "from" not in items["loose"] and "to" not in items["loose"]
    assert image_refs.clean_src("/a/x/@" + "k" * 20 + "/_assets/y") and not image_refs.clean_src(42)


def test_the_page_shows_the_pictures_and_offers_the_new_tools(parse_html):
    page = whole(kinds.render("whiteboard", SOURCE, "Plan"))
    assert f'href="{ASSET}"' in page and "CarlEgidBoardTools" in page and "<script src" not in page
    for act in ("image", "copy", "paste", "duplicate", "style", "zoom-reset", "help"):
        assert f'data-act="{act}"' in page
    assert 'class="board-file"' in page and "carlegid/whiteboard" in page
    assert whiteboard.KIND.capabilities == {"files": True}


def test_the_exports_carry_the_pictures_inside():
    with_asset = {**SOURCE, "_assets/pic1": PNG}
    drawn = kinds.export("whiteboard", "svg", with_asset, "Plan").content.decode()
    assert drawn.count(f'href="{DATA}"') == 2 and ASSET not in drawn
    missing = kinds.export("whiteboard", "svg", SOURCE, "Plan").content.decode()
    assert missing.count("<image ") == 1 and 'fill="#f1f1f1"' in missing        # no bytes: an empty frame
    html = kinds.export("whiteboard", "html", with_asset, "Plan").content.decode()
    assert ASSET not in html.split('id="carlegid-source"')[1]
    assert "pdf" in whiteboard.EXPORTS
    assert set(EXPORT_ASSET_FORMATS["whiteboard"]) >= {"svg", "png", "pdf", "html"}


def test_the_pdf_prints_the_drawing_at_its_size(monkeypatch):
    printed = {}

    def fake(html, filename):
        printed.update(html=html, filename=filename)
        return ExportResult(True, filename, "application/pdf", b"%PDF-1.4")
    monkeypatch.setattr(whiteboard, "html_to_pdf", fake)
    result = whiteboard.EXPORTS["pdf"].run({**SOURCE, "_assets/pic1": PNG}, "Plan")
    assert result.ok and printed["filename"] == "Plan.pdf"
    assert "@page { size: " in printed["html"] and printed["html"].count(DATA) == 2
