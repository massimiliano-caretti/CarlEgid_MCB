"""A slide's charts and free shapes: read from slides.md (a ```chart block, <!-- shape: --> lines) and slides.json,
written back the same by the engine and by the page's writer (slides_model.js in node), drawn the same, to the
character, by slides_draw.py and assets/slides_objects.js (node), exported as native PowerPoint charts, shapes and
connectors; the series colours readable on every theme; the editor's tools (insert, select, drag, resize, nudge,
undo, the data grid, save) driven with real clicks and keys in headless Chrome, and absent for a reader."""

from __future__ import annotations

import importlib.util
import io
import json
import random
import re
import shutil
import subprocess

import pytest

from engine.assistant.artifacts import kinds
from engine.assistant.artifacts.kinds.base import ASSETS
from engine.assistant.artifacts.kinds.slides_draw import object_html
from engine.assistant.artifacts.kinds.slides_layouts import THEME_COLOURS, series_colours
from engine.assistant.artifacts.kinds.slides_model import deck_json, deck_markdown, read
from engine.assistant.artifacts.kinds.slides_objects import chart, shape
from engine.assistant.artifacts.kinds.slides_page import page_data
from tests.unit.assistant.artifacts.kinds import page_driver as driver
from tests.unit.assistant.artifacts.kinds.page_driver import BRIDGE, opened, published

DECK = """# Launch

Spring

```chart line x=50 y=20 w=45 h=60 title="Growth, %22real%22"
Month, Users
Jan, 10
"Feb, late", 1.5e1
```

---

# Results
<!-- background: #1f3a5f -->

```chart column x=52 y=24 w=42 h=66 title="Revenue"
Quarter, 2025, 2026
Q1, 10, 12
"| x", 3, 4
```

<!-- shape: arrow x=10 y=80 w=30 h=-10 stroke=red -->
<!-- shape: rounded x=10 y=60 w=20 h=10 fill=blue text="Go%0Alive > now" -->

Notes: say it

---

# Plain

Text
"""
WRITER = r"""
const vm = require("node:vm"), fs = require("node:fs"), path = require("node:path");
const context = vm.createContext({});
vm.runInContext(fs.readFileSync(path.join(process.argv[1], "slides_model.js"), "utf8"), context);
const M = context.CarlEgidSlideModel, deck = M.create(JSON.parse(process.argv[2]));
console.log(JSON.stringify({ md: M.toMarkdown(deck), json: M.toJSON(deck) }));
"""
DRAWER = r"""
const vm = require("node:vm"), fs = require("node:fs"), path = require("node:path");
const context = vm.createContext({});
vm.runInContext(fs.readFileSync(path.join(process.argv[1], "slides_objects.js"), "utf8"), context);
const D = context.CarlEgidSlideObjects, items = JSON.parse(fs.readFileSync(0, "utf8"));
console.log(JSON.stringify(items.map((pair) => {
  const made = pair[0] === "chart" ? D.chart(pair[1], pair[2]) : D.shape(pair[1], pair[2]);
  return made ? [made, D.html(made)] : null;
})));
"""
node = pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")


def test_objects_round_trip_through_markdown_and_json():
    deck = read({"slides.md": DECK})
    first, second = deck.slides[0].objects, deck.slides[1].objects
    assert first == [{"chart": "line", "x": 50, "y": 20, "w": 45, "h": 60, "title": 'Growth, "real"',
                      "data": [["Month", "Users"], ["Jan", "10"], ["Feb, late", "1.5e1"]]}]
    assert [item.get("chart") or item.get("shape") for item in second] == ["column", "arrow", "rounded"]
    assert second[0]["data"][2] == ["| x", "3", "4"]
    assert second[1] == {"shape": "arrow", "x": 10, "y": 80, "w": 30, "h": -10, "fill": "none", "stroke": "#b91c1c",
                         "text": ""}
    assert second[2]["fill"] == "#1d4ed8" and second[2]["text"] == "Go\nlive > now"
    assert deck.slides[1].notes == "say it" and deck.slides[1].layout != "section"     # a chart is content
    text = deck_markdown(deck)
    again = read({"slides.md": text})
    assert [s.objects for s in again.slides] == [s.objects for s in deck.slides]
    assert deck_markdown(again) == text
    as_json = deck_json(deck)
    assert as_json["slides"][0]["objects"][0]["data"][1] == ["Jan", 10]                  # numbers as numbers
    from_json = read({"slides.json": json.dumps(as_json)})
    assert deck_json(from_json)["slides"] == as_json["slides"]
    assert from_json.slides[0].objects[0]["data"][2] == ["Feb, late", "15"]             # a JSON number, written plain
    table = read({"slides.md": "# T\n\n```chart pie\n| Part | Share |\n|---|--:|\n| A | 3 |\n| B | 1 |\n```\n"})
    assert table.slides[0].objects[0]["data"] == [["Part", "Share"], ["A", "3"], ["B", "1"]]   # a Markdown table too
    bad = read({"slides.md": '# A\n\n<!-- shape: star x=1 -->\n<!-- shape: rect x=-50 y=500 w=900 fill=url(x) -->\n'})
    assert bad.slides[0].objects == [{"shape": "rect", "x": 0, "y": 80, "w": 100, "h": 20, "fill": "accent",
                                      "stroke": "none", "text": ""}]


@node
def test_the_page_writes_the_same_source():
    deck = read({"slides.md": DECK})
    done = subprocess.run(["node", "-e", WRITER, str(ASSETS), json.dumps(page_data(deck, ()))], capture_output=True,
                          text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    written = json.loads(done.stdout)
    assert written["md"] == deck_markdown(deck)
    assert written["json"]["slides"] == deck_json(deck)["slides"]


def _random_objects(count: int) -> list:
    rng = random.Random(7)
    words = ["Q1", "Nord", "über 3", "a<b", "x,y", '"q"', "", "1.5", "-2", "1e3", "très long nom de catégorie"]
    items = []
    for _ in range(count):
        if rng.random() < .55:
            rows = [[""] + [rng.choice(words) for _ in range(rng.randint(1, 3))]]
            for _ in range(rng.randint(0, 9)):
                rows.append([rng.choice(words)] + [rng.choice([str(rng.randint(-50, 400)), str(rng.random() * 9),
                                                               rng.choice(words)]) for _ in range(len(rows[0]) - 1)])
            items.append(["chart", rng.choice(["column", "bar", "line", "pie", "donut", "radar"]),
                          {"x": rng.uniform(-10, 110), "y": rng.uniform(-10, 110), "w": rng.uniform(0, 120),
                           "h": rng.uniform(0, 120), "title": rng.choice(words), "data": rows,
                           "stacked": rng.choice(["", "yes", "100", "100%", "percent", True, False, None, 100.0, "no"]),
                           "x_title": rng.choice(words), "y_title": rng.choice(words + ["  two   words "])}])
        else:
            items.append(["shape", rng.choice(["rect", "rounded", "ellipse", "line", "arrow", "star"]),
                          {"x": rng.uniform(-10, 110), "y": rng.uniform(-10, 110), "w": rng.uniform(-60, 120),
                           "h": rng.uniform(-60, 120), "fill": rng.choice(["accent", "blue", "#abc", "none", "x"]),
                           "stroke": rng.choice(["ink", "muted", "#123456", ""]), "text": rng.choice(words),
                           "rot": rng.choice([0, 15, -30, 359.96, "45", 720.5, None, rng.uniform(-400, 400)])}])
    return items


@node
def test_the_page_draws_the_same_markup():
    items = _random_objects(240)
    done = subprocess.run(["node", "-e", DRAWER, str(ASSETS)], input=json.dumps(items), capture_output=True,
                          text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    drawn = json.loads(done.stdout)
    for (kind, name, item), page in zip(items, drawn):
        made = chart(name, item) if kind == "chart" else shape(name, item)
        if made is None:
            assert page is None
            continue
        assert page[0] == made
        assert page[1] == object_html(made)


def test_a_chart_is_read_out_and_its_colours_read_on_every_theme():
    item = chart("column", {"title": "Sales", "data": [["", "2025", "2026"], ["Q1", "10", "12"], ["Q2", "-3", "x"]]})
    html = object_html(item)
    assert 'role="img"' in html and "aria-label=" in html and "Q1: 2025 10, 2026 12" in html
    assert "<title>2026 · Q1: 12</title>" in html and "sl-k1" in html and "sl-k2" in html

    def luminance(hex_colour: str) -> float:
        channels = [int(hex_colour[i:i + 2], 16) / 255 for i in (1, 3, 5)]
        lin = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
        return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]

    for name, theme in THEME_COLOURS.items():
        for colour in (theme["accent"],) + series_colours(name):
            light, dark = sorted((luminance(colour), luminance(theme["bg"])), reverse=True)
            assert (light + 0.05) / (dark + 0.05) >= 3, (name, colour)


def test_the_export_page_draws_them_and_a_reader_gets_no_tools():
    built = kinds.render("slides", {"slides.md": DECK}, "Deck")
    page = built["index.html"].decode("utf-8")
    assert '<div id="ce-edit" data-kind="slides"' in page
    tools = [name for name in built if name.startswith("_vendor/carlegid-slides-edit.")]
    assert len(tools) == 1 and b"CarlEgidSlideChartGrid" in built[tools[0]]
    assert "CarlEgidSlideChartGrid" not in page and "slides_objects_edit" not in page   # the tools are not inlined
    exported = kinds.export("slides", "html", {"slides.md": DECK}, "Deck").content.decode("utf-8")
    assert 'class="sl-obj sl-chart" data-obj="line"' in exported and 'data-obj="arrow"' in exported
    assert "ce-edit" not in exported and "_build/" not in exported


@pytest.mark.skipif(importlib.util.find_spec("pptx") is None, reason="python-pptx is not installed")
def test_pptx_has_native_charts_shapes_and_connectors():
    from pptx import Presentation
    from pptx.enum.chart import XL_CHART_TYPE
    from pptx.enum.shapes import MSO_SHAPE, MSO_SHAPE_TYPE

    made = kinds.export("slides", "pptx", {"slides.md": DECK.replace("```chart column", "```chart donut")}, "Deck")
    assert made.ok
    pages = list(Presentation(io.BytesIO(made.content)).slides)
    charts = [s for s in pages[0].shapes if s.has_chart]
    assert len(charts) == 1 and charts[0].chart.chart_type == XL_CHART_TYPE.LINE_MARKERS
    plot = charts[0].chart.plots[0]
    assert list(plot.categories) == ["Jan", "Feb, late"] and list(plot.series[0].values) == [10, 15]
    assert charts[0].chart.chart_title.text_frame.text == 'Growth, "real"'
    second = pages[1].shapes
    assert [s.chart.chart_type for s in second if s.has_chart] == [XL_CHART_TYPE.DOUGHNUT]
    connectors = [s for s in second if s.shape_type == MSO_SHAPE_TYPE.LINE]
    assert len(connectors) == 1 and b"tailEnd" in connectors[0]._element.xml.encode()
    rounded = [s for s in second if s.shape_type == MSO_SHAPE_TYPE.AUTO_SHAPE
               and s.auto_shape_type == MSO_SHAPE.ROUNDED_RECTANGLE]
    assert len(rounded) == 1 and rounded[0].text_frame.text.replace("\v", "\n") == "Go\nlive > now"
    assert str(rounded[0].fill.fore_color.rgb) == "1D4ED8"


def _object_count(page) -> int:
    return page.evaluate("(CarlEgidSlideEditor.current().objects || []).length")


def test_insert_drag_resize_nudge_undo_grid_and_save(tmp_path):
    with opened(tmp_path, "slides", {"slides.md": DECK}, "Deck") as (page, errors):
        page.wait_for_selector(".sl-obj-tools", timeout=20000)             # the tools came after the page
        page.locator(".sl-thumb-item").nth(2).click()
        page.locator('.sl-bar [data-act="insert-object"]').click()
        page.locator('.sl-obj-menu [data-kind="shape:rect"]').click()
        assert _object_count(page) == 1
        hit = page.locator(".sl-canvas .sl-hit")
        assert hit.evaluate("n => n === document.activeElement") and hit.get_attribute("aria-pressed") == "true"
        start = page.evaluate("Object.assign({}, CarlEgidSlideEditor.current().objects[0])")
        assert (start["x"], start["y"], start["w"], start["h"]) == (35, 40, 30, 20)

        slide = page.locator(".sl-canvas .slide").bounding_box()
        box = hit.bounding_box()                                            # drag it by a tenth of the slide
        page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
        page.mouse.down()
        for step in range(1, 6):
            page.mouse.move(box["x"] + box["width"] / 2 + slide["width"] * .1 * step / 5,
                            box["y"] + box["height"] / 2 + slide["height"] * .1 * step / 5)
        page.mouse.up()
        moved = page.evaluate("CarlEgidSlideEditor.current().objects[0]")
        assert abs(moved["x"] - 45) <= .3 and abs(moved["y"] - 50) <= .3 and moved["w"] == 30
        corner = page.locator('.sl-canvas .sl-handle[data-h="se"]').bounding_box()   # resize from a corner
        page.mouse.move(corner["x"] + corner["width"] / 2, corner["y"] + corner["height"] / 2)
        page.mouse.down()
        page.mouse.move(corner["x"] + corner["width"] / 2 - slide["width"] * .1, corner["y"] + corner["height"] / 2, steps=4)
        page.mouse.up()
        assert abs(page.evaluate("CarlEgidSlideEditor.current().objects[0].w") - 20) <= .3

        hit.focus()
        page.keyboard.press("Shift+ArrowRight")                             # 10 px, then 1 px
        page.keyboard.press("ArrowDown")
        nudged = page.evaluate("CarlEgidSlideEditor.current().objects[0]")
        assert abs(nudged["x"] - moved["x"] - round(1000 / slide["width"], 1)) <= .15
        assert nudged["y"] > moved["y"]
        assert page.locator(".sl-canvas .sl-hit").evaluate("n => n === document.activeElement")
        page.keyboard.press("Control+z")                                    # one step back each
        page.keyboard.press("Control+z")
        assert page.evaluate("CarlEgidSlideEditor.current().objects[0].x") == moved["x"]

        panel = page.locator(".sl-obj-panel")                               # the panel: fill, text
        panel.locator('[data-k="fill-#15803d"]').click()
        panel.locator('[data-k="text"]').fill("Next step")
        panel.locator('[data-k="text"]').press("Tab")
        assert page.locator(".sl-canvas .sl-shape-text").inner_text() == "Next step"
        assert page.evaluate("CarlEgidSlideEditor.current().objects[0].fill") == "#15803d"

        page.locator('.sl-bar [data-act="insert-object"]').click()          # a chart and its data grid
        page.locator('.sl-obj-menu [data-kind="chart:bar"]').click()
        assert _object_count(page) == 2
        page.keyboard.press("Enter")                                        # into the panel
        assert panel.locator('[data-k="chart"]').evaluate("n => n === document.activeElement")
        panel.locator('[data-k="title"]').fill("Visits")
        panel.locator('[data-k="title"]').press("Tab")
        panel.locator('[data-k="g1-1"]').fill("12")
        panel.locator('[data-k="g1-1"]').press("Tab")
        panel.locator('[data-k="add-series"]').click()
        panel.locator('[data-k="g1-2"]').fill("7")
        panel.locator('[data-k="g1-2"]').press("Tab")
        panel.locator('[data-k="drop-r3"]').click()
        assert panel.locator('[data-k="g0-2"]').input_value() == "Series 2"
        figure = page.locator('.sl-canvas .sl-chart[data-obj="bar"]')
        assert "Visits" in figure.inner_html() and "A: Value 12, Series 2 7" in figure.locator("svg").get_attribute("aria-label")
        page.locator('.sl-canvas .sl-hit[data-i="1"]').focus()
        page.keyboard.press("Delete")
        assert _object_count(page) == 1
        page.keyboard.press("Control+z")
        assert _object_count(page) == 2

        page.locator('.sl-bar [data-act="save"]').click()
        page.wait_for_function("window.__log.publish.length > 0", timeout=5000)
        saved = published(page, "slides.md")
        assert re.search(r'<!-- shape: rect x=[\d.]+ y=[\d.]+ w=20 h=20 fill=#15803d stroke=none text="Next step" -->', saved)
        assert '```chart bar x=10 y=26 w=80 h=64 title="Visits"\n, Value, Series 2\nA, 12, 7\nB, 5, \n```' in saved
        assert read({"slides.md": saved}).slides[2].objects[1]["data"][1] == ["A", "12", "7"]
        assert errors == []


def test_a_line_on_a_phone_in_the_dark_and_no_tools_for_a_reader(tmp_path, monkeypatch):
    with opened(tmp_path, "slides", {"slides.md": DECK}, "Deck", width=390, height=800, color_scheme="dark",
                has_touch=True) as (page, errors):
        page.wait_for_selector(".sl-obj-tools", timeout=20000)
        page.locator(".sl-thumb-item").nth(1).tap()
        arrow = page.locator('.sl-canvas .sl-hit[data-i="1"]')               # the arrow: its own thin frame
        arrow.tap()
        assert arrow.get_attribute("aria-pressed") == "true" and page.locator(".sl-canvas .sl-handle").count() == 2
        assert page.locator('.sl-obj-panel [data-k="fill-accent"]').count() == 0   # a line has no fill
        page.locator('.sl-obj-panel [data-k="stroke-accent"]').tap()
        assert 'data-obj="arrow" style="--s:var(--sl-accent)"' in page.locator(".sl-canvas .sl-objects").inner_html()
        assert errors == []
    reader = BRIDGE.replace('role: "owner", capabilities', 'role: "viewer", capabilities')
    assert reader != BRIDGE
    monkeypatch.setattr(driver, "BRIDGE", reader)
    with opened(tmp_path / "reader", "slides", {"slides.md": DECK}, "Deck") as (page, errors):
        page.wait_for_selector(".sl-thumb-item", timeout=20000)
        page.wait_for_function("document.readyState === 'complete'")
        page.wait_for_timeout(400)
        assert page.locator(".sl-obj-tools").count() == 0 and page.evaluate("!window.CarlEgidSlideObjects")
        assert page.evaluate("performance.getEntriesByType('resource').filter((r) => r.name.includes('_build/')).length") == 0
        page.locator(".sl-thumb-item").nth(1).click()                         # the engine's drawing still shows
        assert page.locator('.sl-canvas .sl-chart[data-obj="column"] svg[role="img"]').count() == 1
        assert errors == []
