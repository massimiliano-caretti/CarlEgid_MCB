"""The slides kind: the outline (Markdown or JSON) split into slides, the deck page with its editor, its exports."""

from __future__ import annotations

import importlib.util
import io
import json

import pytest

from engine.assistant.artifacts import kinds
from engine.assistant.artifacts.kinds import pdf, slides_pptx
from engine.assistant.artifacts.kinds.slides import KIND, outline
from tests.support.kind_pages import whole

DECK = """# Opening <b>
Welcome

Note: greet the room

# Second
- one
- two

---

## Third
```
# not a new slide
---
```
"""
JSON_DECK = {"title": "Plan", "slides": [{"title": "A", "bullets": ["x", "y"], "notes": "n"}, {"body": "## B"}, "C"]}


def test_markdown_outline_splits_on_headings_and_rules():
    _, found = outline({"slides.md": DECK})
    assert [slide.title for slide in found] == ["Opening <b>", "Second", "Third"]
    assert found[0].notes == "greet the room" and "Note:" not in found[0].body
    assert "# not a new slide" in found[2].body


def test_deck_page_has_one_section_per_slide(parse_html):
    files = kinds.render("slides", {"slides.md": DECK})
    parsed = parse_html(whole(files))                                     # its kind code inline
    html = whole(files)
    assert parsed.count("section", **{"class": "slide"}) == 3
    assert parsed.count("aside", **{"class": "notes"}) == 3
    assert "<title>Opening &lt;b&gt;</title>" in html and parsed.self_contained()
    code = [script for script in parsed.scripts if not script.startswith("{")]           # not the JSON islands
    assert len(code) == 1 and "ArrowRight" in code[0]                                   # only the kind's own script
    assert "CarlEgidSlideEditor" in code[0] and "CarlEgidSlideShow" in code[0] and "CarlEgidOffice" in code[0]
    assert "@media print" in html and "sl-progress-bar" in html and "sl-presenter" in html
    assert parsed.count("div", **{"class": "sl-bar"}) == 1 and parsed.count("ol", **{"class": "sl-thumbs"}) == 1
    island = json.loads(next(script for script in parsed.scripts if script.startswith('{"title"')))
    assert [slide["layout"] for slide in island["slides"]] == ["title", "content", "content"]
    assert island["slides"][0]["md"] == {"title": "Opening <b>", "subtitle": "Welcome"}
    assert island["slides"][0]["notes"] == "greet the room" and island["format"] == "md"


def test_json_outline(parse_html):
    source = {"slides.json": json.dumps(JSON_DECK)}
    assert KIND.validate(source) == []
    parsed = parse_html(kinds.render("slides", source)["index.html"])
    assert parsed.count("section", **{"class": "slide"}) == 3 and parsed.count("li") == 2
    exported = json.loads(kinds.export("slides", "json", {"slides.md": DECK}).content)
    assert len(exported["slides"]) == 3 and exported["title"] == "Opening <b>"


def test_validate():
    assert KIND.validate({}) == ["a deck needs slides.md or slides.json (its outline)"]
    assert "line 1 column 2" in KIND.validate({"slides.json": "{"})[0]
    assert KIND.validate({"slides.md": "  \n"}) == ["the outline has no slide"]


def test_pptx_absent_answers_not_installed(monkeypatch):
    real = importlib.util.find_spec
    monkeypatch.setattr(importlib.util, "find_spec", lambda name, *a: None if name == "pptx" else real(name, *a))
    result = kinds.export("slides", "pptx", {"slides.md": DECK})
    assert not result.ok and "not installed" in result.message and "pip install python-pptx" in result.message


@pytest.mark.skipif(importlib.util.find_spec("pptx") is None, reason="python-pptx is not installed")
def test_pptx_built_when_installed():
    from pptx import Presentation
    result = kinds.export("slides", "pptx", {"slides.md": DECK}, "My deck")
    assert result.ok and result.filename == "My_deck.pptx"
    deck = Presentation(io.BytesIO(result.content))
    assert len(deck.slides) == 3
    assert deck.slides[0].shapes.title.text == "Opening <b>"
    assert deck.slides[0].notes_slide.notes_text_frame.text == "greet the room"
    body = [shape for shape in deck.slides[1].shapes if shape.has_text_frame and shape != deck.slides[1].shapes.title]
    assert [p.text for p in body[0].text_frame.paragraphs] == ["one", "two"]
    background = deck.slides[0].background.fill.fore_color.rgb
    assert str(background) == "FAF6EF"                                     # the warm theme's background


def test_body_lines_strip_marks():
    assert slides_pptx.body_lines("# T\n- **a** [b](c)\n    - d\n") == [(0, "a b"), (2, "d")]


def test_pdf_absent(monkeypatch):
    from engine.assistant.artifacts.kinds import office
    monkeypatch.setattr(office, "missing_office", lambda: "LibreOffice is not installed")
    monkeypatch.setattr(pdf, "_find_browser", lambda: None)
    monkeypatch.setattr(pdf, "_find_wkhtmltopdf", lambda: None)
    assert kinds.export("slides", "pdf", {"slides.md": DECK}).message == pdf.NO_PDF_TOOL


def test_sloppy_decks_are_read():
    fenced = "```markdown\n## One\n- a\n\n## Two\n- b\n```\n"
    files = kinds.render("slides", {"slides.md": fenced})
    assert files["slides.md"] == b"## One\n- a\n\n## Two\n- b"                    # the fence removed
    assert len(outline({"slides.md": fenced})[1]) == 2                           # ## titles split the deck
    loose = '{"slides": [{"title": "A", "bullets": ["x",]},], }'
    assert [slide.title for slide in outline({"slides.json": loose})[1]] == ["A"] and KIND.validate(
        {"slides.json": loose}) == []


TABLE_DECK = """# Cities

Before the table

| City | People | Note |
| --- | ---: | :-: |
| Rome | 2.8 M | **capital** |
| Milan | 1.4 M | a \\| b |

After the table

---

# Picture
<!-- layout: image-text; fit: cover -->

![Wide](wide.png)

Beside
"""


def _png(width: int, height: int) -> bytes:
    from PIL import Image
    out = io.BytesIO()
    Image.new("RGB", (width, height), (200, 80, 40)).save(out, "PNG")
    return out.getvalue()


def test_pptx_tables_are_tables_and_images_fill_or_fit():
    pytest.importorskip("pptx")
    pytest.importorskip("PIL")
    from pptx import Presentation
    made = kinds.export("slides", "pptx", {"slides.md": TABLE_DECK, "wide.png": _png(400, 100)}, "Deck")
    assert made.ok, made.message
    deck = Presentation(io.BytesIO(made.content))
    shapes = list(deck.slides[0].shapes)
    tables = [shape for shape in shapes if shape.has_table]
    assert len(tables) == 1
    grid = tables[0].table
    assert [[grid.cell(r, c).text for c in range(3)] for r in range(3)] == [
        ["City", "People", "Note"], ["Rome", "2.8 M", "capital"], ["Milan", "1.4 M", "a | b"]]
    assert grid.cell(1, 1).text_frame.paragraphs[0].alignment == 3                 # right, as the rule says
    texts = [shape.text_frame.text for shape in shapes if shape.has_text_frame]
    assert "Before the table" in texts and "After the table" in texts and not any("|" in text for text in texts)
    order = sorted((shape.top, "table" if shape.has_table else shape.text_frame.text) for shape in shapes
                   if shape.has_table or (shape.has_text_frame and "table" in shape.text_frame.text))
    assert [name for _, name in order] == ["Before the table", "table", "After the table"]
    picture = next(shape for shape in deck.slides[1].shapes if shape.shape_type == 13)
    assert picture.crop_left > 0.2 and picture.crop_top == 0                        # cover: the sides cut
    whole = kinds.export("slides", "pptx", {"slides.md": TABLE_DECK.replace("; fit: cover", ""),
                                            "wide.png": _png(400, 100)}, "Deck")
    picture = next(shape for shape in Presentation(io.BytesIO(whole.content)).slides[1].shapes if shape.shape_type == 13)
    assert picture.crop_left == 0 and picture.width > 4 * picture.height * 0.95        # contain: all of it


def test_the_image_fit_round_trips():
    from engine.assistant.artifacts.kinds.slides_model import deck_json, deck_markdown, read
    deck = read({"slides.md": TABLE_DECK})
    assert [slide.fit for slide in deck.slides] == ["contain", "cover"]
    assert "fit: cover -->" in deck_markdown(deck) and deck_json(deck)["slides"][1]["fit"] == "cover"
    assert read({"slides.json": json.dumps(deck_json(deck))}).slides[1].fit == "cover"
    html = kinds.render("slides", {"slides.md": TABLE_DECK})["index.html"].decode()
    assert '"fit": "cover"' in html or '"fit":"cover"' in html
