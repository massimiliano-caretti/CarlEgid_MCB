"""
Text and controls that stay inside their box, checked in headless Chrome on the kinds' real pages (the AppliCE audit
of 2026-12-22):

  - slides: a slide whose text is taller than the slide gets smaller type (--sl-fit, assets/slides_fit.js) in the
    editor, the thumbnails, the deck, while typing and in the exported page (the pdf and png are printed from it);
    the .pptx writes the smaller size (slides_pptx_build._fitted);
  - whiteboard: a sticky note's text wraps to the note's width and the note grows to it, typed in the page or laid
    out from board.txt, on screen and in the .svg export;
  - concept map: on a phone the toolbar scrolls inside the window instead of widening the page (Download and Find
    were out of reach);
  - document: where the window is too narrow for the text column and the floating Download / Edit pills side by
    side, the title starts below them instead of under them.
"""

from __future__ import annotations

import io
import json
import re

import pytest

from engine.assistant.artifacts import kinds
from engine.assistant.artifacts.examples import BY_NAME, source
from engine.assistant.artifacts.kinds import board_text
from tests.support.applice_browser import BRIDGE, browser, render, watch_errors

playwright = pytest.importorskip("playwright.sync_api")

LINE = "A rather long point that keeps going to see whether the slide cuts it off at the bottom edge"
LONG_DECK = {"slides.md": "# A crowded slide\n\n" + "\n".join(f"- {LINE} {n}" for n in range(14))
             + "\n\n---\n\n# A short one\n\n- Only this\n"}
SENTENCE = "Call the plumber about the sink pipe, then buy the tiles and the glue before the weekend starts"

# the bottom of the slide's last text line against the slide's own bottom edge, for every slide on the page
CUT = """(selector) => [...document.querySelectorAll(selector)].filter(s => s.getBoundingClientRect().height > 0).map(s => {
  const box = s.getBoundingClientRect(), inner = s.querySelector('.slide-inner');
  const last = [...inner.querySelectorAll('li, p, h1')].pop().getBoundingClientRect();
  return { fit: s.style.getPropertyValue('--sl-fit'), inside: last.bottom <= box.bottom + 0.5 };
})"""


def _page(chrome, index, width=1280, height=860, scheme="light"):
    page = chrome.new_page(viewport={"width": width, "height": height}, color_scheme=scheme, locale="en-US")
    errors = watch_errors(page)
    page.add_init_script(BRIDGE)
    page.goto(index.as_uri())
    page.wait_for_timeout(600)
    return page, errors


def test_a_crowded_slide_gets_smaller_type_everywhere_it_is_shown(tmp_path):
    index = render(tmp_path / "page", "slides", LONG_DECK, "Deck")
    with playwright.sync_playwright() as p:
        chrome = browser(p)
        try:
            page, errors = _page(chrome, index)
            canvas = page.evaluate(CUT, ".sl-canvas .slide")[0]
            assert canvas["inside"] and 0.5 <= float(canvas["fit"]) < 0.9, canvas
            page.locator(".sl-thumb-item").nth(1).click()
            page.wait_for_timeout(200)
            assert page.evaluate(CUT, ".sl-canvas .slide")[0]["fit"] == ""            # a short slide keeps its size
            page.locator(".sl-canvas [data-region=body]").click()
            page.keyboard.press("Control+End")
            for n in range(14):
                page.keyboard.press("Enter")
                page.keyboard.type(f"{LINE} {n}")
            page.wait_for_timeout(300)
            typed = page.evaluate(CUT, ".sl-canvas .slide")[0]
            assert typed["inside"] and typed["fit"], typed                          # refitted while typing
            page.keyboard.press("Control+a")
            page.keyboard.press("Delete")
            page.keyboard.type("Short again")
            page.wait_for_timeout(300)
            assert page.evaluate(CUT, ".sl-canvas .slide")[0]["fit"] == ""          # and back to full size
            page.locator('[data-act="present"]').click()
            page.locator(".sl-show:not([hidden])").wait_for(timeout=3000)
            page.keyboard.press("Home")
            page.wait_for_timeout(200)
            shown = page.evaluate(CUT, ".sl-show .slide")
            assert shown and all(one["inside"] for one in shown), shown
            assert errors == []
            page.close()

            exported = tmp_path / "export.html"
            exported.write_bytes(kinds.export("slides", "html", LONG_DECK, "Deck").content)
            page, errors = _page(chrome, exported)
            page.emulate_media(media="print")                                       # the pdf and png print this
            printed = page.evaluate(CUT, ".deck > .slide")
            assert printed[0]["inside"] and printed[0]["fit"] and printed[1]["fit"] == "", printed
            assert errors == []
        finally:
            chrome.close()


def test_a_crowded_slide_is_smaller_in_the_pptx_too():
    pptx = pytest.importorskip("pptx")
    deck = pptx.Presentation(io.BytesIO(kinds.export("slides", "pptx", LONG_DECK, "Deck").content))

    def body_sizes(slide):
        return {run.font.size.pt for shape in slide.shapes if shape.has_text_frame and shape != slide.shapes.title
                for paragraph in shape.text_frame.paragraphs for run in paragraph.runs if run.font.size}
    crowded, short = (body_sizes(slide) for slide in deck.slides)
    assert short == {22.0} and len(crowded) == 1 and 11 <= crowded.pop() < 18
    example = pptx.Presentation(io.BytesIO(kinds.export("slides", "pptx", source("solar_system"), "S").content))
    assert all(body_sizes(slide) <= {22.0, 24.0} for slide in example.slides)     # what fitted keeps its size


def _note_state(page):
    return page.evaluate("""() => [...document.querySelectorAll('.board-svg [data-id]')].filter(g => g.querySelector('.note-paper')).map(g => {
      const paper = g.querySelector('.note-paper').getBoundingClientRect(), text = g.querySelector('text');
      const lines = [...text.querySelectorAll('tspan')].map(t => t.getBoundingClientRect());
      return { lines: lines.length, right: Math.max(...lines.map(r => r.right)) <= paper.right + 1,
               bottom: Math.max(...lines.map(r => r.bottom)) <= paper.bottom + 1 };
    })""")


def test_a_long_sticky_note_wraps_and_grows(tmp_path):
    index = render(tmp_path / "page", "whiteboard", {"board.json": json.dumps({"items": []})}, "Board")
    with playwright.sync_playwright() as p:
        chrome = browser(p)
        try:
            page, errors = _page(chrome, index)
            page.locator('[data-act="tool-note"]').click()
            page.mouse.click(400, 300)
            page.locator("textarea.board-editor").wait_for(timeout=3000)
            page.keyboard.type(SENTENCE)
            page.mouse.click(1100, 700)
            typed = _note_state(page)
            assert len(typed) == 1 and typed[0]["lines"] >= 5 and typed[0]["right"] and typed[0]["bottom"], typed
            page.keyboard.press("Control+s")
            page.wait_for_timeout(500)
            saved = json.loads(page.evaluate("window.__published[window.__published.length - 1].files['board.json']"))
            assert saved["items"][0]["text"] == SENTENCE                        # the words as typed, wrapped when drawn
            assert errors == []
            page.close()

            simple = {"board.txt": f"note: {SENTENCE} {SENTENCE}\nnote: {'Supercalifragilistic' * 4}\nbox: Fine"}
            page, errors = _page(chrome, render(tmp_path / "simple", "whiteboard", simple, "Board"))
            laid = _note_state(page)
            assert len(laid) == 2 and all(one["right"] and one["bottom"] for one in laid), laid
            assert errors == []
        finally:
            chrome.close()


def test_the_svg_export_wraps_a_note_as_the_page_does():
    board = {"items": [{"type": "note", "x": 0, "y": 0, "w": 200, "h": 140, "text": SENTENCE, "size": 18,
                        "color": "#fde68a"}]}
    svg = kinds.export("whiteboard", "svg", {"board.json": json.dumps(board)}, "B").content.decode()
    spans = re.findall(r"<tspan[^>]*>([^<]*)</tspan>", svg)
    assert spans == board_text.note_lines(board["items"][0]) and len(spans) >= 5
    assert all(len(line) <= 17 for line in spans) and " ".join(spans) == SENTENCE
    laid, _ = board_text.parse(f"note: {SENTENCE} {SENTENCE} {SENTENCE}")
    note = laid["items"][0]
    assert note["size"] < 18 or note["h"] > 140                             # smaller letters, or a taller note
    assert board_text.note_height(note) <= note["h"]


def test_the_concept_map_toolbar_scrolls_inside_a_phone(tmp_path):
    example = BY_NAME["water_cycle_map"]
    index = render(tmp_path / "page", example.kind, source(example.name), example.title)
    with playwright.sync_playwright() as p:
        chrome = browser(p)
        try:
            page, errors = _page(chrome, index, width=390, height=844)
            assert page.evaluate("document.documentElement.scrollWidth") <= 390
            download = page.locator(".cm-export summary")
            download.scroll_into_view_if_needed()
            box = download.bounding_box()
            assert box and box["x"] >= 0 and box["x"] + box["width"] <= 390, box
            download.click()
            assert page.locator(".cm-menu button").first.is_visible()
            assert errors == []
        finally:
            chrome.close()


@pytest.mark.parametrize("width", [390, 700])
def test_the_document_title_is_clear_of_the_floating_buttons(tmp_path, width):
    example = BY_NAME["lemon_risotto"]
    index = render(tmp_path / "page", example.kind, source(example.name), example.title)
    with playwright.sync_playwright() as p:
        chrome = browser(p)
        try:
            page, errors = _page(chrome, index, width=width)
            bar = page.locator(".doc-bar .doc-view").bounding_box()
            title = page.locator("main.document h1").bounding_box()
            assert title["y"] >= bar["y"] + bar["height"], (bar, title)
            assert errors == []
        finally:
            chrome.close()
