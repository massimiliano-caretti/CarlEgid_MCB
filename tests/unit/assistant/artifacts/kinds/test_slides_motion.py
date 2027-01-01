"""The slides' motion (slides_motion.py): a slide's transition and its builds read from slides.md / slides.json and
written back the same by the engine and by the page's writer (slides_model.js in node); exported to PowerPoint as
real <p:transition> and <p:timing> (the reopened XML checked, LibreOffice's reading too when it is installed); set
from the editor's motion popover and played step by step in the presentation with real keys and clicks in headless
Chrome (and without movement under prefers-reduced-motion); never in the printed deck."""

from __future__ import annotations

import importlib.util
import io
import json
import shutil
import subprocess
import zipfile

import pytest

from engine.assistant.artifacts import kinds
from engine.assistant.artifacts.kinds.base import ASSETS
from engine.assistant.artifacts.kinds.slides_layouts import slide_html
from engine.assistant.artifacts.kinds.slides_model import deck_json, deck_markdown, read
from engine.assistant.artifacts.kinds.slides_motion import clean_builds
from engine.assistant.artifacts.kinds.slides_page import page_data
from tests.unit.assistant.artifacts.kinds.page_driver import opened, published

DECK = """# Launch
<!-- transition: zoom -->

Spring

---

# Goals
<!-- transition: slide; build: body fly each, title fade, nowhere fade, body appear -->

- one
- two
- three

<!-- shape: rect x=10 y=70 w=30 h=12 fill=accent stroke=none text="Go" build=fade -->

```chart column x=55 y=30 w=40 h=50 build=fly
Quarter, Sales
Q1, 1
Q2, 3
```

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


def test_motion_is_read_written_and_drawn():
    deck = read({"slides.md": DECK})
    goals = deck.slides[1]
    assert deck.slides[0].transition == "zoom" and goals.transition == "slide"
    assert goals.builds == [{"region": "body", "effect": "fly", "each": True}, {"region": "title", "effect": "fade"}]
    assert [item.get("build") for item in goals.objects] == ["fade", "fly"]
    text = deck_markdown(deck)
    assert "<!-- transition: slide; build: body fly each, title fade -->" in text
    assert 'text="Go" build=fade -->' in text and "```chart column x=55 y=30 w=40 h=50 build=fly" in text
    again = read({"slides.md": text})
    assert [(s.transition, s.builds, s.objects) for s in again.slides] == [(s.transition, s.builds, s.objects)
                                                                           for s in deck.slides]
    as_json = deck_json(deck)
    assert as_json["slides"][1]["build"] == "body fly each, title fade" and as_json["slides"][1]["transition"] == "slide"
    assert as_json["slides"][1]["objects"][0]["build"] == "fade"
    assert read({"slides.json": json.dumps(as_json)}).slides[1].builds == goals.builds
    listed = read({"slides.json": json.dumps({"slides": [{"title": "A", "body": "x", "transition": "dissolve",
                                                          "build": [{"region": "body", "effect": "fly-in"}]}]})})
    assert listed.slides[0].transition == "fade" and listed.slides[0].builds == [{"region": "body", "effect": "fly"}]
    assert clean_builds("title spin, body fade, body fly", ("title", "body")) == [{"region": "body", "effect": "fade"}]
    html = slide_html(goals, 1)
    assert 'data-transition="slide"' in html
    assert 'data-region="body" data-build="fly" data-build-at="1" data-build-each=""' in html
    assert 'data-build="fade" class="sl-obj sl-shape"' in html and 'data-build="fly" class="sl-obj sl-chart"' in html
    assert "data-build" not in slide_html(deck.slides[2], 2) and "data-transition" not in slide_html(deck.slides[2], 2)


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_the_page_writes_the_motion_back_the_same():
    deck = read({"slides.md": DECK})
    found = subprocess.run(["node", "-e", WRITER, str(ASSETS), json.dumps(page_data(deck, ()))], capture_output=True,
                           text=True, timeout=30, check=True)
    written = json.loads(found.stdout)
    assert written["md"] == deck_markdown(deck)
    assert written["json"]["slides"] == deck_json(deck)["slides"]


def _pptx_xml(files: dict) -> tuple[bytes, list[str]]:
    made = kinds.export("slides", "pptx", files, "Deck")
    assert made.ok, made.message
    with zipfile.ZipFile(io.BytesIO(made.content)) as package:
        return made.content, [package.read(f"ppt/slides/slide{n}.xml").decode("utf-8") for n in (1, 2, 3)]


@pytest.mark.skipif(importlib.util.find_spec("pptx") is None, reason="python-pptx is not installed")
def test_pptx_carries_real_transitions_and_animations():
    from pptx import Presentation
    from pptx.oxml.ns import qn

    content, xml = _pptx_xml({"slides.md": DECK})
    assert '<p:transition spd="med"><p:zoom dir="in"/></p:transition>' in xml[0] and "<p:timing" not in xml[0]
    assert "<p:push" in xml[1] and xml[1].index("</p:clrMapOvr>") < xml[1].index("<p:transition") < xml[1].index("<p:timing")
    assert "<p:transition" not in xml[2] and "<p:timing" not in xml[2]
    deck = Presentation(io.BytesIO(content))
    page = deck.slides[1]
    effects = page._element.findall(".//" + qn("p:cTn") + "[@presetClass='entr']")
    # three list items flying in one by one, the title fading, the shape fading, the chart flying in
    assert [(e.get("presetID"), e.get("presetSubtype")) for e in effects] == [("2", "4")] * 3 + [("10", "0")] * 2 + [("2", "4")]
    assert all(e.get("nodeType") == "clickEffect" for e in effects)
    targets = [t.get("spid") for t in page._element.iter(qn("p:spTgt"))]
    body = next(shape for shape in page.shapes if shape.has_text_frame and shape.text_frame.text.startswith("one"))
    ranges = [(r.get("st"), r.get("end")) for r in page._element.iter(qn("p:pRg"))]
    assert str(body.shape_id) in targets and ("0", "0") in ranges and ("2", "2") in ranges
    assert page.shapes.title.shape_id in {int(spid) for spid in targets}
    chart = next(shape for shape in page.shapes if shape.has_chart)
    assert page._element.find(f".//{qn('p:bldGraphic')}[@spid='{chart.shape_id}']") is not None
    assert page._element.find(f".//{qn('p:bldP')}[@spid='{body.shape_id}'][@build='p']") is not None
    ids = [int(n.get("id")) for n in page._element.iter(qn("p:cTn"))]
    assert ids == sorted(ids) and len(set(ids)) == len(ids)                    # unique, in the document's order


@pytest.mark.slow
@pytest.mark.skipif(importlib.util.find_spec("pptx") is None or shutil.which("soffice") is None,
                    reason="python-pptx or LibreOffice is not installed")
def test_libreoffice_reads_the_motion(tmp_path):
    content, _ = _pptx_xml({"slides.md": DECK})
    (tmp_path / "deck.pptx").write_bytes(content)
    subprocess.run(["soffice", f"-env:UserInstallation=file://{tmp_path}/profile", "--headless", "--convert-to", "odp",
                    "--outdir", str(tmp_path), str(tmp_path / "deck.pptx")], capture_output=True, timeout=180, check=True)
    with zipfile.ZipFile(tmp_path / "deck.odp") as package:
        text = package.read("content.xml").decode("utf-8")
    assert "ooo-entrance-fly-in" in text and "ooo-entrance-fade-in" in text
    assert 'smil:type="fade"' in text or "transition-type" in text or "smil:type" in text


def test_motion_from_the_editor_and_played_step_by_step(tmp_path):
    with opened(tmp_path, "slides", {"slides.md": DECK}, "Deck") as (page, errors):
        page.wait_for_selector('.sl-bar [data-act="motion"]', timeout=20000)
        page.locator(".sl-thumb-item").nth(2).click()                               # "Plain": nothing moves yet
        page.locator(".sl-canvas [data-region='body']").click()
        page.locator('.sl-bar [data-act="motion"]').click()
        pop = page.locator(".sl-motion-pop")
        pop.locator('[data-k="tr-fade"]').click()
        pop.locator('[data-k="fx-fly"]').click()
        pop.locator('[data-k="each"]').check()
        assert page.locator(".sl-canvas .slide").get_attribute("data-transition") == "fade"
        assert page.locator(".sl-canvas [data-region='body']").get_attribute("data-build-each") == ""
        assert pop.locator(".sl-mo-order li").count() == 1
        page.keyboard.press("Escape")
        page.keyboard.press("Control+z")                                             # one undo step each
        assert page.locator(".sl-canvas [data-region='body']").get_attribute("data-build-each") is None
        page.keyboard.press("Control+y")
        assert "\u2726" in page.locator(".sl-thumb-item").nth(2).locator(".sl-thumb-number").evaluate(
            "n => getComputedStyle(n, '::after').content")
        page.locator('.sl-bar [data-act="save"]').click()
        page.wait_for_function("window.__log.publish.length > 0", timeout=5000)
        assert "<!-- transition: fade; build: body fly each -->" in published(page, "slides.md")

        page.locator(".sl-thumb-item").nth(1).click()                                # "Goals", from its slide
        page.locator('.sl-bar [data-act="present"]').click()
        page.wait_for_selector(".sl-show:not([hidden])")
        stage = page.locator(".sl-show-stage")
        waiting = "document.querySelectorAll('.sl-show-stage > .slide:last-child .sl-wait').length"
        assert page.evaluate(waiting) == 6                                           # 3 items, title, shape, chart
        assert stage.locator(".slide:last-child .sl-title").evaluate("n => getComputedStyle(n).visibility") == "hidden"
        page.keyboard.press("ArrowRight")                                            # the first item flies in
        first = stage.locator(".slide:last-child li").first
        assert page.evaluate(waiting) == 5 and "sl-in" in first.get_attribute("class")
        assert first.evaluate("n => getComputedStyle(n).animationName") == "sl-fly"
        box = stage.bounding_box()
        page.mouse.click(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)   # a click goes on too
        assert page.evaluate(waiting) == 4
        page.keyboard.press("ArrowLeft")                                             # back takes the last one away
        assert page.evaluate(waiting) == 5
        for _ in range(5):
            page.keyboard.press("ArrowRight")
        assert page.evaluate(waiting) == 0 and page.locator(".sl-show-count").inner_text() == "2 / 3"
        page.keyboard.press("ArrowRight")                                            # the next slide fades in
        assert page.locator(".sl-show-count").inner_text() == "3 / 3"
        assert "sl-tr-fade" in stage.locator(".slide:last-child").get_attribute("class")
        assert stage.locator(".slide").count() == 2                                  # the one before, under it
        page.wait_for_function("document.querySelectorAll('.sl-show-stage > .slide').length === 1", timeout=3000)
        page.keyboard.press("ArrowLeft")                                             # back: the slide before, whole
        assert page.locator(".sl-show-count").inner_text() == "2 / 3" and page.evaluate(waiting) == 0
        page.keyboard.press("ArrowLeft")                                             # and its last step taken away
        assert page.locator(".sl-show-count").inner_text() == "2 / 3" and page.evaluate(waiting) == 1
        page.keyboard.press("Escape")
        assert page.locator(".deck .slide .sl-wait").count() == 0                   # the printed deck: whole
        assert errors == []


def test_reduced_motion_keeps_the_steps_without_movement(tmp_path):
    with opened(tmp_path, "slides", {"slides.md": DECK}, "Deck", reduced_motion="reduce", bridge=False) as (page, errors):
        page.wait_for_selector(".sl-thumb-item", timeout=20000)
        page.locator(".sl-thumb-item").first.click()
        page.locator('.sl-bar [data-act="present"]').click()
        page.wait_for_selector(".sl-show:not([hidden])")
        page.keyboard.press("ArrowRight")                                            # a zoom transition: none here
        stage = page.locator(".sl-show-stage")
        assert stage.locator(".slide").count() == 1
        assert "sl-tr-" not in stage.locator(".slide").get_attribute("class")
        page.keyboard.press("ArrowRight")
        item = stage.locator("li").first
        assert item.evaluate("n => getComputedStyle(n).visibility") == "visible"
        assert item.evaluate("n => getComputedStyle(n).animationName") == "none"
        assert page.evaluate("document.querySelectorAll('.sl-show-stage .sl-wait').length") == 5
        assert errors == []


def test_motion_popover_on_a_phone_in_the_dark(tmp_path):
    with opened(tmp_path, "slides", {"slides.md": DECK}, "Deck", width=390, height=800, color_scheme="dark",
                has_touch=True) as (page, errors):
        page.wait_for_selector('.sl-bar [data-act="motion"]', timeout=20000)
        page.locator('.sl-bar [data-act="motion"]').tap()
        pop = page.locator(".sl-motion-pop").bounding_box()
        assert pop["x"] >= 0 and pop["x"] + pop["width"] <= 390
        assert page.locator('.sl-motion-pop [data-k="fx-fade"]').is_disabled()    # nothing chosen on the slide yet
        pressed = page.locator('.sl-motion-pop [data-k="tr-zoom"]')
        assert pressed.get_attribute("aria-pressed") == "true"
        colours = pressed.evaluate("n => [getComputedStyle(n).color, getComputedStyle(n).backgroundColor]")
        assert colours[0] != colours[1]
        assert errors == []
