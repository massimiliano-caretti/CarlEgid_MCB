"""A slide's rotated shapes, stacked charts (normal and to 100%) and a chart's own axis titles: read from slides.md and
slides.json and written back the same by the engine and the page's writer (slides_model.js in node), drawn the same
by slides_draw.py and slides_objects.js (the random comparison lives in test_slides_objects.py), exported natively
to the .pptx (shape rotation, stacked chart types, axis titles), and that .pptx opened by LibreOffice when it is
installed."""

from __future__ import annotations

import importlib.util
import io
import json
import re
import shutil
import subprocess

import pytest

from engine.assistant.artifacts import kinds
from engine.assistant.artifacts.kinds.base import ASSETS
from engine.assistant.artifacts.kinds.office import convert, missing_office
from engine.assistant.artifacts.kinds.slides_draw import object_html
from engine.assistant.artifacts.kinds.slides_model import deck_json, deck_markdown, read
from engine.assistant.artifacts.kinds.slides_objects import chart, shape
from engine.assistant.artifacts.kinds.slides_page import page_data
from tests.unit.assistant.artifacts.kinds.test_slides_objects import WRITER

DECK = """# Sales

```chart column stacked=yes x=8 y=24 w=50 h=66 title="By region" x_title="Quarter" y_title="Units, k"
Quarter, North, South
Q1, 10, 5
Q2, 12, -3
```

```chart bar stacked=100% x=60 y=24 w=36 h=66 x_title="Share"
Team, Done, Open
A, 3, 1
B, 0, 0
```

<!-- shape: rounded x=10 y=10 w=20 h=10 fill=accent stroke=none rot=-15 text="Tilted" -->
<!-- shape: arrow x=40 y=10 w=10 h=0 rot=30 -->
"""
needs_pptx = pytest.mark.skipif(importlib.util.find_spec("pptx") is None, reason="python-pptx is not installed")


def test_rotation_stacking_and_axis_titles_round_trip():
    objects = read({"slides.md": DECK}).slides[0].objects
    column, bars, box, arrow = objects
    assert column["stacked"] == "normal" and column["x_title"] == "Quarter" and column["y_title"] == "Units, k"
    assert bars["stacked"] == "percent" and bars["x_title"] == "Share" and "y_title" not in bars
    assert box["rot"] == 345 and "rot" not in arrow                         # a line points with its ends
    text = deck_markdown(read({"slides.md": DECK}))
    assert ('```chart column x=8 y=24 w=50 h=66 stacked=normal title="By region" x_title="Quarter" '
            'y_title="Units, k"') in text
    assert "```chart bar x=60 y=24 w=36 h=66 stacked=percent x_title=\"Share\"" in text
    assert '<!-- shape: rounded x=10 y=10 w=20 h=10 fill=accent stroke=none rot=345 text="Tilted" -->' in text
    assert read({"slides.md": text}).slides[0].objects == objects
    as_json = deck_json(read({"slides.md": DECK}))
    written = as_json["slides"][0]["objects"]
    assert written[0]["stacked"] == "normal" and written[2]["rot"] == 345 and "stacked" not in json.dumps(written[3])
    assert read({"slides.json": json.dumps(as_json)}).slides[0].objects == objects
    assert chart("line", {"stacked": "yes", "x_title": "t", "data": []}).get("stacked") is None      # lines never stack
    assert "x_title" not in chart("pie", {"x_title": "t", "data": []})                               # nor has a pie axes
    assert "rot" not in shape("rect", {"rot": 720.04}) and "rot" not in shape("rect", {"rot": 360})
    assert shape("ellipse", {"rot": "-0.5"})["rot"] == 359.5


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_the_page_writes_them_the_same():
    deck = read({"slides.md": DECK})
    done = subprocess.run(["node", "-e", WRITER, str(ASSETS), json.dumps(page_data(deck, ()))], capture_output=True,
                          text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    written = json.loads(done.stdout)
    assert written["md"] == deck_markdown(deck)
    assert written["json"]["slides"] == deck_json(deck)["slides"]


def test_the_drawing_stacks_turns_and_titles():
    column, bars, box, _ = read({"slides.md": DECK}).slides[0].objects
    drawn = object_html(column)
    assert '<text class="at"' in drawn and ">Quarter</text>" in drawn and 'transform="rotate(-90 ' in drawn
    assert "<title>South · Q2: -3</title>" in drawn
    percent = object_html(bars)
    assert ">100%</text>" in percent and "<title>Done · A: 3 (75%)</title>" in percent
    assert "<title>Open · B: 0 (0%)</title>" in percent                       # an empty category stays at 0
    assert "transform:rotate(345deg)" in object_html(box)
    page = kinds.export("slides", "html", {"slides.md": DECK}, "Deck").content.decode("utf-8")
    assert "transform:rotate(345deg)" in page and 'class="at"' in page and ".sl-chart .at" in page


@needs_pptx
def test_pptx_has_stacked_charts_axis_titles_and_a_turned_shape():
    from pptx import Presentation
    from pptx.enum.chart import XL_CHART_TYPE
    from pptx.enum.shapes import MSO_SHAPE_TYPE

    made = kinds.export("slides", "pptx", {"slides.md": DECK}, "Deck")
    assert made.ok
    slide = list(Presentation(io.BytesIO(made.content)).slides)[0]
    charts = [s.chart for s in slide.shapes if s.has_chart]
    assert [c.chart_type for c in charts] == [XL_CHART_TYPE.COLUMN_STACKED, XL_CHART_TYPE.BAR_STACKED_100]
    assert charts[0].plots[0].overlap == 100
    assert charts[0].category_axis.axis_title.text_frame.text == "Quarter"
    assert charts[0].value_axis.axis_title.text_frame.text == "Units, k"
    assert charts[1].value_axis.axis_title.text_frame.text == "Share"            # a bar's horizontal axis: its values
    assert not charts[1].category_axis.has_title
    boxes = [s for s in slide.shapes if s.shape_type == MSO_SHAPE_TYPE.AUTO_SHAPE and s.text_frame.text == "Tilted"]
    assert len(boxes) == 1 and boxes[0].rotation == 345


@needs_pptx
@pytest.mark.skipif(missing_office() is not None, reason="LibreOffice is not installed")
def test_libreoffice_opens_the_pptx():
    made = kinds.export("slides", "pptx", {"slides.md": DECK + "\n---\n\n# Second\n"}, "Deck")
    pdf = convert(made.content, ".pptx", "pdf")                 # soffice --headless --convert-to pdf
    assert pdf.startswith(b"%PDF") and pdf.count(b"/Type /Page\n") + pdf.count(b"/Type/Page") >= 1


EDITED = """# Plan

<!-- shape: rect x=40 y=40 w=20 h=10 fill=accent stroke=none text="Box" -->

```chart column x=5 y=5 w=30 h=40
Quarter, A, B
Q1, 1, 3
Q2, 2, 2
```
"""


def _objects(page) -> list:
    return page.evaluate("JSON.parse(JSON.stringify(CarlEgidSlideEditor.current().objects))")


def _middle(box) -> tuple[float, float]:
    return box["x"] + box["width"] / 2, box["y"] + box["height"] / 2


def test_turn_resize_stack_and_titles_in_the_editor(tmp_path):
    from tests.unit.assistant.artifacts.kinds.page_driver import opened, published

    with opened(tmp_path, "slides", {"slides.md": EDITED}, "Deck") as (page, errors):
        page.wait_for_selector(".sl-obj-tools", timeout=20000)
        page.locator(".sl-thumb-item").nth(0).click()
        hit = page.locator('.sl-canvas .sl-hit[data-i="0"]')
        hit.click()
        assert page.locator('.sl-canvas .sl-handle[data-h="rot"]').count() == 1
        handle = page.locator('.sl-canvas .sl-handle[data-h="rot"]').bounding_box()
        slide = page.locator(".sl-canvas .slide").bounding_box()
        cx, cy = slide["x"] + .5 * slide["width"], slide["y"] + .45 * slide["height"]       # the box's middle
        page.mouse.move(*_middle(handle))
        page.mouse.down()
        page.keyboard.down("Shift")                                         # Shift: steps of 15 degrees
        for step in range(1, 6):
            page.mouse.move(cx + 200 * step / 5, cy - 200 + 190 * step / 5 + 3)
        page.keyboard.up("Shift")
        page.mouse.up()
        assert _objects(page)[0]["rot"] == 90
        hit_style = hit.get_attribute("style")
        assert "rotate(90deg)" in hit_style                                  # the frame turns with it
        assert "transform:rotate(90deg)" in page.locator('.sl-canvas .sl-shape[data-obj="rect"]').get_attribute("style")

        hit.focus()
        page.keyboard.press("]")                                            # 15 degrees on, then 1 back
        page.keyboard.press("{")
        assert _objects(page)[0]["rot"] == 104
        page.keyboard.press("[")                                            # back to the step below
        assert _objects(page)[0]["rot"] == 90
        before = _objects(page)[0]
        east = page.locator('.sl-canvas .sl-handle[data-h="e"]').bounding_box()   # turned: the right side is below
        page.mouse.move(*_middle(east))
        page.mouse.down()
        page.mouse.move(_middle(east)[0], _middle(east)[1] + slide["height"] * .1, steps=4)
        page.mouse.up()
        after = _objects(page)[0]
        assert abs(after["w"] - before["w"] - 90 / 16) <= .3 and after["h"] == before["h"]
        assert abs((after["y"] + after["h"] / 2) - (before["y"] + before["h"] / 2) - 5) <= .3      # its far side kept
        hit.focus()
        page.keyboard.press("Alt+ArrowRight")                                # by keys: along its own side too
        nudged = _objects(page)[0]
        assert nudged["w"] > after["w"] and nudged["h"] == after["h"]
        panel = page.locator(".sl-obj-panel")
        panel.locator('[data-k="rot"]').fill("-30")
        panel.locator('[data-k="rot"]').press("Tab")
        assert _objects(page)[0]["rot"] == 330

        page.locator('.sl-canvas .sl-hit[data-i="1"]').click()               # the chart: stacked to 100%, titles
        panel.locator('[data-k="stacked"]').select_option("percent")
        panel.locator('[data-k="x_title"]').fill("Quarter")
        panel.locator('[data-k="x_title"]').press("Tab")
        panel.locator('[data-k="y_title"]').fill("Share")
        panel.locator('[data-k="y_title"]').press("Tab")
        figure = page.locator('.sl-canvas .sl-chart[data-obj="column"]').inner_html()
        assert ">100%</text>" in figure and 'class="at"' in figure and ">Share</text>" in figure
        assert "<title>A · Q1: 1 (25%)</title>" in figure
        page.locator('.sl-canvas .sl-hit[data-i="1"]').focus()
        page.keyboard.press("Control+z")                                     # one step back: the y title goes
        assert "y_title" not in _objects(page)[1] and _objects(page)[1]["x_title"] == "Quarter"
        page.locator('.sl-bar [data-act="save"]').click()
        page.wait_for_function("window.__log.publish.length > 0", timeout=5000)
        saved = published(page, "slides.md")
        assert re.search(r"<!-- shape: rect x=[\d.]+ y=[\d.]+ w=[\d.]+ h=10 fill=accent stroke=none rot=330 "
                         r'text="Box" -->', saved)
        assert '```chart column x=5 y=5 w=30 h=40 stacked=percent x_title="Quarter"\n' in saved
        assert read({"slides.md": saved}).slides[0].objects[1]["stacked"] == "percent"
        assert errors == []
