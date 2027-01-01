"""The slides' own background and text box styles: read from slides.md / slides.json, written back the same by the
engine and by the page's writer (slides_model.js in node), drawn in the page (light or dark text on the colour) and in
the pptx (the slide's fill, the runs' colour and size); the slide sorter, the colours popover and the laser pointer
driven with real clicks, keys and taps in headless Chrome."""

from __future__ import annotations

import importlib.util
import io
import json
import shutil
import subprocess

import pytest

from engine.assistant.artifacts import kinds
from engine.assistant.artifacts.kinds.base import ASSETS
from engine.assistant.artifacts.kinds.slides_layouts import slide_html
from engine.assistant.artifacts.kinds.slides_model import deck_json, deck_markdown, read
from engine.assistant.artifacts.kinds.slides_page import page_data
from tests.unit.assistant.artifacts.kinds.page_driver import opened, published

DECK = """# Launch
<!-- background: #1F3A5F; style: title color=#B91C1C size=2, subtitle size=-1, nowhere size=2 -->

Spring

---

# Goals

- one
- two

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


def test_background_and_styles_round_trip_and_draw():
    deck = read({"slides.md": DECK})
    first = deck.slides[0]
    assert first.background == "#1f3a5f"
    assert first.styles == {"title": {"color": "#b91c1c", "size": 2}, "subtitle": {"size": -1}}   # unknown region dropped
    assert deck.slides[1].background == "" and deck.slides[1].styles == {}
    text = deck_markdown(deck)
    assert "<!-- background: #1f3a5f; style: title color=#b91c1c size=2, subtitle size=-1 -->" in text
    again = read({"slides.md": text})
    assert [(s.background, s.styles) for s in again.slides] == [(s.background, s.styles) for s in deck.slides]
    as_json = deck_json(deck)
    assert as_json["slides"][0]["background"] == "#1f3a5f" and as_json["slides"][0]["styles"]["title"]["size"] == 2
    from_json = read({"slides.json": json.dumps(as_json)})
    assert from_json.slides[0].styles == first.styles and from_json.slides[0].background == "#1f3a5f"
    html = slide_html(first, 0)
    assert 'data-bg="#1f3a5f"' in html and "--sl-ink: #ffffff" in html                 # light text on a dark colour
    assert 'data-rsize="2" style="color: #b91c1c"' in html
    light = read({"slides.md": "# A\n<!-- background: #fde68a -->\n"}).slides[0]
    assert "--sl-ink: #1a1714" in slide_html(light, 0)
    bad = read({"slides.md": '# A\n<!-- background: red; style: title color=url(x) size=9 -->\n'}).slides[0]
    assert bad.background == "" and bad.styles == {"title": {"size": 3}}               # only #hex, size kept in -2..3
    if shutil.which("node"):                                                           # the page writes the same
        done = subprocess.run(["node", "-e", WRITER, str(ASSETS), json.dumps(page_data(deck, ()))], capture_output=True,
                              text=True, timeout=60)
        assert done.returncode == 0, done.stderr
        written = json.loads(done.stdout)
        assert written["md"] == text
        assert written["json"]["slides"][0]["styles"] == as_json["slides"][0]["styles"]


@pytest.mark.skipif(importlib.util.find_spec("pptx") is None, reason="python-pptx is not installed")
def test_pptx_fills_the_slide_and_styles_the_runs():
    from pptx import Presentation
    from pptx.util import Pt

    made = kinds.export("slides", "pptx", {"slides.md": DECK}, "Deck")
    assert made.ok
    pages = list(Presentation(io.BytesIO(made.content)).slides)
    fill = pages[0].background.fill
    assert str(fill.fore_color.rgb) == "1F3A5F"
    runs = {run.text: run for shape in pages[0].shapes if shape.has_text_frame
            for paragraph in shape.text_frame.paragraphs for run in paragraph.runs}
    assert str(runs["Launch"].font.color.rgb) == "B91C1C" and runs["Launch"].font.size == Pt(54 * 1.32)
    assert str(runs["Spring"].font.color.rgb) == "FFFFFF"                              # readable on the dark fill
    assert runs["Spring"].font.size == Pt(24 * .9)
    assert str(pages[1].background.fill.fore_color.rgb) != "1F3A5F"


def test_colours_popover_sorter_and_laser(tmp_path):
    with opened(tmp_path, "slides", {"slides.md": DECK}, "Deck") as (page, errors):
        page.wait_for_selector(".sl-thumb-item", timeout=20000)
        page.locator(".sl-thumb-item").nth(1).click()
        page.locator(".sl-canvas [data-region='body']").click()                     # a text box first
        page.locator('.sl-bar [data-act="style"]').click()
        page.locator('.sl-style-pop .sl-swatch[aria-label="Blue"]').click()
        page.locator(".sl-style-pop .sl-size", has_text="115%").click()
        body = page.locator(".sl-canvas [data-region='body']")
        assert body.evaluate("n => getComputedStyle(n).color") == "rgb(29, 78, 216)"
        assert body.get_attribute("data-rsize") == "1"
        page.locator(".sl-style-pop .sl-bg-pick").evaluate(
            "n => { n.value = '#fde68a'; n.dispatchEvent(new Event('change', {bubbles: true})); }")
        assert page.locator(".sl-canvas .slide").get_attribute("data-bg") == "#fde68a"
        page.keyboard.press("Escape")
        page.keyboard.press("Control+z")                                             # one undo step each
        assert page.locator(".sl-canvas .slide").get_attribute("data-bg") is None

        page.locator('.sl-work [data-act="sorter"]').click()                        # the sorter
        items = page.locator(".sl-sort-item")
        assert items.count() == 3 and page.locator(".sl-sort-item.chosen").get_attribute("data-index") == "1"
        page.keyboard.press("Alt+ArrowRight")                                       # move "Goals" after "Plain"
        assert page.evaluate("CarlEgidSlideEditor.deck().slides.map((s) => s.md.title)") == ["Launch", "Plain", "Goals"]
        first, last = items.nth(0).bounding_box(), items.nth(2).bounding_box()      # drag "Launch" to the end
        page.mouse.move(first["x"] + 40, first["y"] + 30)
        page.mouse.down()
        for step in range(1, 11):
            page.mouse.move(first["x"] + 40 + (last["x"] + last["width"] - 10 - first["x"] - 40) * step / 10,
                            first["y"] + 30 + (last["y"] + 30 - first["y"] - 30) * step / 10)
        page.mouse.up()
        assert page.evaluate("CarlEgidSlideEditor.deck().slides.map((s) => s.md.title)") == ["Plain", "Goals", "Launch"]
        page.keyboard.press("Enter")                                                # open the chosen one
        assert page.locator(".sl-sorter").count() == 0
        assert page.locator(".sl-canvas [data-region='title']").inner_text() == "Launch"

        page.locator('.sl-bar [data-act="save"]').click()
        page.wait_for_function("window.__log.publish.length > 0", timeout=5000)
        saved = published(page, "slides.md")
        assert saved.index("# Plain") < saved.index("# Goals") < saved.index("# Launch")
        assert "style: body color=#1d4ed8 size=1" in saved and "background: #1f3a5f" in saved

        page.locator('.sl-bar [data-act="present"]').click()                        # the laser pointer
        page.wait_for_selector(".sl-show:not([hidden])")
        page.keyboard.press("l")
        stage = page.locator(".sl-show-stage").bounding_box()
        page.mouse.move(stage["x"] + 200, stage["y"] + 150)
        dot = page.locator(".sl-laser")
        assert dot.is_visible() and "translate(" in dot.evaluate("n => n.style.transform")
        before = page.locator(".sl-show-count").inner_text()
        page.mouse.click(stage["x"] + 200, stage["y"] + 150)                       # pointing does not go on
        assert page.locator(".sl-show-count").inner_text() == before
        page.keyboard.press("l")
        assert not dot.is_visible()
        page.keyboard.press("Escape")
        assert errors == []


def test_sorter_and_popover_on_a_phone_in_the_dark(tmp_path):
    with opened(tmp_path, "slides", {"slides.md": DECK}, "Deck", width=390, height=800, color_scheme="dark",
                has_touch=True) as (page, errors):
        page.wait_for_selector(".sl-thumb-item", timeout=20000)
        page.locator('.sl-bar [data-act="style"]').tap()
        pop = page.locator(".sl-style-pop").bounding_box()
        assert pop["x"] >= 0 and pop["x"] + pop["width"] <= 390
        assert page.locator(".sl-style-pop .sl-swatch").first.is_disabled()         # no text box chosen yet
        page.keyboard.press("Escape")
        page.locator('.sl-work [data-act="sorter"]').tap()
        grid = page.locator(".sl-sort-grid").bounding_box()
        assert grid["width"] <= 390 and page.locator(".sl-sort-item").count() == 3
        assert page.evaluate("getComputedStyle(document.querySelector('.sl-sorter')).backgroundColor") != "rgb(255, 255, 255)"
        page.locator(".sl-sort-item").nth(2).tap()                                  # choose, then open
        page.locator(".sl-sort-item").nth(2).tap()
        assert page.locator(".sl-sorter").count() == 0
        assert page.locator(".sl-canvas [data-region='title']").inner_text() == "Plain"
        assert errors == []
