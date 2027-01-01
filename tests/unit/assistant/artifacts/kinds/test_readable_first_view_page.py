"""
The first view of every AppliCE that shows a diagram or a canvas is readable at first sight (assets/readable_view.js),
in headless Chrome: the shipped examples of the mermaid, concept map, project map, whiteboard and design kinds, in the
viewer's side panel (about 600 px wide), on a desktop and on a phone, light and dark:

  - the main text (the size most of the drawing's characters are set in) is at least 12 CSS px on screen;
  - the first view shows content, not an empty corner (labels wholly inside the drawing's area: three, one on a phone);
  - "Zoom to fit" (the button) still brings every part into view, however small.
"""

from __future__ import annotations

import pytest

from engine.assistant.artifacts.examples import BY_NAME, source
from tests.support.applice_browser import BRIDGE, browser, render, watch_errors

playwright = pytest.importorskip("playwright.sync_api")

READABLE_PX = 12

# example: (the drawing's area, its labels, the "fit all" control, what shows the page is drawn)
KINDS = {
    "sign_in_flow": ("#diagram", "#diagram .nodeLabel, #diagram text", '.diagram-tools [data-action="fit"]',
                     "#diagram svg .node"),
    "water_cycle_map": (".cm-stage", ".cm-n text", ".cm-fit", ".cm-n"),
    "weather_station_map": (".pm-stage", ".pm-name", ".pm-fit", ".pm-n"),
    "project_board": ("main.board", ".board-svg .board-text", 'button[data-act="fit"]', ".board-svg [data-id]"),
    "app_wireframe": (".stage", ".canvas-svg text", '.toolbar [data-tool="fit"]', ".canvas-svg [data-id]"),
}

# the on-screen size of each label: its font size times the scale it is drawn at (SVG: its screen matrix; HTML in a
# foreignObject: its drawn width over its layout width), the character-weighted median, and how many labels lie
# wholly inside the area
MEASURE = """([area, labels]) => {
  const room = document.querySelector(area).getBoundingClientRect();
  const sizes = [];
  let inside = 0;
  for (const label of document.querySelectorAll(labels)) {
    const chars = (label.textContent || "").trim().length;
    if (!chars) continue;
    const font = parseFloat(getComputedStyle(label).fontSize) || 0, box = label.getBoundingClientRect();
    let scale = 1;
    if (label instanceof SVGGraphicsElement) {
      const m = label.getScreenCTM();
      scale = Math.sqrt(Math.abs(m.a * m.d - m.b * m.c));
    } else if (label.offsetWidth) {
      scale = box.width / label.offsetWidth;
    }
    sizes.push({ px: font * scale, chars });
    if (box.width > 0 && box.left >= room.left - 1 && box.right <= room.right + 1 && box.top >= room.top - 1
        && box.bottom <= room.bottom + 1) inside += 1;
  }
  sizes.sort((a, b) => a.px - b.px);
  const total = sizes.reduce((sum, one) => sum + one.chars, 0);
  let seen = 0, main = 0;
  for (const one of sizes) { seen += one.chars; if (seen * 2 >= total) { main = one.px; break; } }
  return { main, inside, count: sizes.length };
}"""

OUTSIDE = """([area, labels]) => {
  const room = document.querySelector(area).getBoundingClientRect();
  return [...document.querySelectorAll(labels)].filter((label) => {
    const box = label.getBoundingClientRect();
    return box.width > 0 && (box.left < room.left - 1 || box.top < room.top - 1 || box.right > room.right + 1
                             || box.bottom > room.bottom + 1);
  }).length;
}"""


def _first_view(chrome, index, selectors, width, height, scheme):
    area, labels, _fit, drawn = selectors
    context = chrome.new_context(viewport={"width": width, "height": height}, reduced_motion="reduce",
                                 color_scheme=scheme, locale="en-US")
    page = context.new_page()
    errors = watch_errors(page)
    page.add_init_script(BRIDGE)
    page.goto(index.as_uri())
    page.wait_for_selector(drawn)
    page.wait_for_timeout(250)                                # the first fit runs once the drawing is laid out
    return page, context, errors, page.evaluate(MEASURE, [area, labels])


@pytest.mark.parametrize("name", list(KINDS))
@pytest.mark.parametrize("width, height, scheme", [(600, 830, "light"), (600, 830, "dark"), (1280, 800, "light"),
                                                   (390, 800, "dark")])
def test_the_first_view_is_readable(tmp_path, name, width, height, scheme):
    example = BY_NAME[name]
    index = render(tmp_path / "page", example.kind, source(example.name), example.title)
    with playwright.sync_playwright() as p:
        chrome = browser(p)
        try:
            page, context, errors, seen = _first_view(chrome, index, KINDS[name], width, height, scheme)
            assert seen["count"] >= 5, seen
            assert seen["main"] >= READABLE_PX, (name, width, seen)
            assert seen["inside"] >= (3 if width >= 600 else 1), (name, width, seen)   # a phone: a corner of a wide one
            assert errors == []
            context.close()
        finally:
            chrome.close()


@pytest.mark.parametrize("name", list(KINDS))
def test_fit_all_still_shows_everything(tmp_path, name):
    example = BY_NAME[name]
    index = render(tmp_path / "page", example.kind, source(example.name), example.title)
    area, labels, fit, _drawn = KINDS[name]
    with playwright.sync_playwright() as p:
        chrome = browser(p)
        try:
            page, context, errors, _seen = _first_view(chrome, index, KINDS[name], 600, 830, "light")
            page.locator(fit).click()
            page.wait_for_timeout(250)
            assert page.evaluate(OUTSIDE, [area, labels]) == 0
            assert errors == []
            context.close()
        finally:
            chrome.close()


@pytest.mark.parametrize("width", [600, 800, 1280])
def test_the_design_canvas_keeps_its_height_when_the_inspector_moves_below(tmp_path, width):
    # under 900 px the inspector stacks below the canvas; the canvas must keep its own height (not shrink to the
    # drawing's height, as "flex: 1" with a zero basis did in a column)
    example = BY_NAME["app_wireframe"]
    index = render(tmp_path / "page", example.kind, source(example.name), example.title)
    with playwright.sync_playwright() as p:
        chrome = browser(p)
        try:
            page = chrome.new_page(viewport={"width": width, "height": 830})
            page.goto(index.as_uri())
            page.wait_for_selector(".canvas-svg [data-id]")
            height = page.evaluate("document.querySelector('.stage').getBoundingClientRect().height")
            assert height >= 0.6 * 830, (width, height)
        finally:
            chrome.close()
