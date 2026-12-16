"""
The infographic's drawn blocks (kinds/infographic_charts.py): pie, donut, line and pictogram lines read and written
back, drawn as accessible SVG with no script; in headless Chrome at 1280 and 390 px, light and dark, they are
coloured from the theme, the line chart picks its wide or narrow drawing, a fraction of an icon is lit, and the page
has no error; the square and story PNGs have their sizes, and the PDF and the video carry the new blocks.
"""

from __future__ import annotations

import json
import re
import shutil
import struct
import subprocess

import pytest

from engine.assistant.artifacts import kinds
from engine.assistant.artifacts.kinds import infographic_charts as charts, page_media
from engine.assistant.artifacts.kinds.infographic_text import normalize, parse, to_text
from engine.assistant.artifacts.kinds.pdf import pdf_printer
from tests.support.applice_browser import browser, render, watch_errors

TEXT = """# A garden in numbers
Made-up values for a test
accent: teal

## Where the water goes
donut: Lawn | 45
donut: Vegetables | 30
donut: Flowers <b>15</b> | 15
donut: Trees | 10

## Harvest by crop
pie: Tomatoes | 12
pie: Beans | 7

## Rain over the year
unit: mm
point: Jan | 80
point: Feb | 65
point: Mar | 70
point: Apr | 55
point: May | 40
point: Jun | 20
point: Jul | 10
point: Aug | 15
point: Sep | 45
point: Oct | 90
point: Nov | 110
point: Dec | 95

## Temperature change
unit: °C
line: 2019 | -1.5
line: 2020 | 0.5
line: 2021 | 2.25

## Plants that survived
icons: 7 | 10 | of every 10 seedlings | leaf
icons: 3.5 | 5 | of 5 days with rain | drop
icons: 4/6 | visitors came back

source: made-up numbers for a test
"""


def _png_size(data: bytes) -> tuple[int, int]:
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    return struct.unpack(">II", data[16:24])


def test_the_new_lines_make_blocks_and_read_back():
    data = parse(TEXT)
    assert [block["type"] for block in data["blocks"]] == ["donut", "pie", "line", "line", "pictogram"]
    assert data["blocks"][2]["unit"] == "mm" and len(data["blocks"][2]["items"]) == 12
    assert data["blocks"][3]["items"][0] == {"label": "2019", "value": -1.5}            # a line may go below zero
    icons = data["blocks"][4]["items"]
    assert icons[0] == {"value": 7.0, "total": 10.0, "label": "of every 10 seedlings", "icon": "leaf"}
    assert icons[2] == {"value": 4.0, "total": 6.0, "label": "visitors came back", "icon": "person"}
    assert parse(to_text(data)) == data
    loose = normalize({"blocks": [{"type": "pictogram", "items": [{"value": "3 of 4", "label": "x", "icon": "rocket"},
                                                                  {"value": 500, "total": 1000}, {"value": "x"}]},
                                  {"type": "pie", "items": {"a": 2, "b": -1}}, {"type": "line", "items": []}]})
    assert loose["blocks"][0]["items"] == [{"value": 3.0, "total": 4.0, "label": "x", "icon": "person"},
                                           {"value": 100.0, "total": 100.0, "label": "", "icon": "person"}]
    assert loose["blocks"][1]["items"] == [{"label": "a", "value": 2.0}] and len(loose["blocks"]) == 2


def test_the_charts_are_accessible_svg_with_no_script(parse_html):
    html = kinds.export("infographic", "html", {"infographic.md": TEXT}).content.decode()   # the page, no editor
    page = parse_html(html)
    assert page.self_contained() and page.count("script") == 0
    assert "Flowers &lt;b&gt;15&lt;/b&gt;" in html and "<b>15</b>" not in html.replace("<b>15%</b>", "")
    labels = re.findall(r'role="img" aria-label="([^"]*)"', html)
    assert "Lawn: 45 (45%), Vegetables: 30 (30%), Flowers &lt;b&gt;15&lt;/b&gt;: 15 (15%), Trees: 10 (10%)" in labels
    assert "Jan: 80 mm, Feb: 65 mm" in labels[2] and labels[2] == labels[3]               # wide and narrow
    assert "3.5/5: of 5 days with rain" in labels
    assert html.count('class="ig-slice"') == 6 and html.count('class="ig-on"') == 7 + 4 + 4
    assert html.count("<symbol") == 3 and 'id="ig-icon-car"' not in html                 # only the icons used
    assert 'clip-path="url(#ig-clip-5-1)"' in html and '<rect width="12.00" height="24"/>' in html
    assert "fill=\"var(" not in html and "stroke=\"var(" not in html                     # var() only in styles


def test_ticks_are_round_and_cover_the_values():
    assert charts._ticks(0, 110) == [0, 50, 100, 150]
    assert charts._ticks(-1.5, 2.25) == [-2, -1, 0, 1, 2, 3]
    assert charts._ticks(5, 5)[0] <= 5 <= charts._ticks(5, 5)[-1]
    assert charts.amount(1234.5, "mm") == "1,234.5 mm" and charts.amount(30, "%") == "30%"


playwright = pytest.importorskip("playwright.sync_api")


@pytest.mark.parametrize("width, scheme", [(1280, "light"), (390, "dark")])
def test_the_charts_in_the_browser(tmp_path, width, scheme):
    index = render(tmp_path / "page", "infographic", {"infographic.md": TEXT}, "Garden")
    with playwright.sync_playwright() as p:
        chrome = browser(p)
        try:
            context = chrome.new_context(viewport={"width": width, "height": 900}, color_scheme=scheme,
                                         has_touch=width < 500)
            page = context.new_page()
            errors = watch_errors(page)
            page.goto(index.as_uri())
            page.wait_for_timeout(2600)                                  # the entrance has played
            shown = page.evaluate("""() => [...document.querySelectorAll('.ig-line-svg')]
                .map((svg) => getComputedStyle(svg).display !== 'none' ? svg.classList[1] : '')""")
            wide = width > 600
            assert shown == (["ig-line-wide", "", "ig-line-wide", ""] if wide else ["", "ig-line-narrow", "", "ig-line-narrow"])
            slice_colour = page.locator(".ig-slice").first.evaluate("node => getComputedStyle(node).stroke")
            off, lit = (page.locator(f".ig-icons {name}").first.evaluate("node => getComputedStyle(node).fill")
                        for name in (".ig-off", ".ig-on"))
            assert slice_colour.startswith("rgb") and lit != off and lit.startswith("rgb")
            card = page.locator(".ig-block").first.evaluate("node => getComputedStyle(node).backgroundColor")
            tick = page.locator(".ig-line-svg:visible .ig-tick").first.evaluate("node => getComputedStyle(node).fill")
            assert tick != card
            half = page.locator(".ig-pictos clipPath rect").bounding_box()
            assert half and 0 < half["width"] < 30                                         # half an icon lit
            text = page.locator(".ig-line-svg:visible .ig-x").first.bounding_box()
            assert text["height"] >= 9                                                    # readable on a phone
            assert page.evaluate("() => document.documentElement.scrollWidth") <= width
            assert errors == []
        finally:
            chrome.close()


@pytest.mark.skipif(page_media.missing_browser() is not None, reason="no Chrome here")
@pytest.mark.parametrize("name, size", [("png-square", (1080, 1080)), ("png-story", (1080, 1920))])
def test_the_square_and_story_pictures(name, size):
    result = kinds.KINDS["infographic"].exports[name].run({"infographic.md": TEXT}, "Garden")
    assert result.ok, result.message
    assert result.filename == f"Garden-{name[4:]}.png" and _png_size(result.content) == size
    assert len(result.content) > 40_000                                                  # drawn, not blank


@pytest.mark.skipif(pdf_printer() is None, reason="no PDF printer (Chrome / wkhtmltopdf) here")
def test_the_pdf_carries_the_charts():
    result = kinds.KINDS["infographic"].exports["pdf"].run({"infographic.md": TEXT}, "Garden")
    assert result.ok, result.message
    assert result.content.startswith(b"%PDF") and len(result.content) > 20_000


@pytest.mark.skipif(page_media.missing_browser() is not None or not shutil.which("ffmpeg") or not shutil.which("ffprobe"),
                    reason="no Chrome or ffmpeg here")
def test_the_video_plays_the_charts(tmp_path):
    result = kinds.KINDS["infographic"].exports["mp4"].run({"infographic.md": TEXT}, "Garden")
    assert result.ok, result.message
    video = tmp_path / "garden.mp4"
    video.write_bytes(result.content)
    probe = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "json", str(video)],
                           capture_output=True, text=True, timeout=60, check=True)
    assert float(json.loads(probe.stdout)["format"]["duration"]) > 5
