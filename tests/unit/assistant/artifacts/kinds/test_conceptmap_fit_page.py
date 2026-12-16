"""
The concept map's "Fit to screen" (the button, or the key 0) in headless Chrome with a real mouse and keyboard: every
idea of the shipped example is inside the view, on a desktop and on a phone (the readable floor of the first view no
longer keeps a third of the map out of it).
"""

from __future__ import annotations

import pytest

from engine.assistant.artifacts.examples import BY_NAME, source
from tests.support.applice_browser import browser, render, watch_errors

playwright = pytest.importorskip("playwright.sync_api")

OUTSIDE = """() => {
  const stage = document.querySelector('.cm-stage').getBoundingClientRect();
  const nodes = [...document.querySelectorAll('.cm-n')];
  return [nodes.length, nodes.filter((node) => { const b = node.getBoundingClientRect();
    return b.left < stage.left - 1 || b.top < stage.top - 1 || b.right > stage.right + 1 || b.bottom > stage.bottom + 1;
  }).length];
}"""


@pytest.mark.parametrize("width", [1280, 390])
def test_fit_shows_every_idea(tmp_path, width):
    example = BY_NAME["water_cycle_map"]
    index = render(tmp_path / "page", example.kind, source(example.name), example.title)
    with playwright.sync_playwright() as p:
        chrome = browser(p)
        try:
            context = chrome.new_context(viewport={"width": width, "height": 800}, reduced_motion="reduce")
            page = context.new_page()
            errors = watch_errors(page)
            page.goto(index.as_uri())
            page.wait_for_selector(".cm-n")
            stage = page.locator(".cm-stage").bounding_box()
            page.mouse.move(stage["x"] + stage["width"] / 2, stage["y"] + stage["height"] / 2)
            page.mouse.down()
            page.mouse.move(stage["x"] + stage["width"] / 2 + 300, stage["y"] + stage["height"] / 2 + 200, steps=4)
            page.mouse.up()
            page.locator(".cm-fit").click()
            page.wait_for_timeout(200)
            total, outside = page.evaluate(OUTSIDE)
            assert total >= 10 and outside == 0, (total, outside)
            page.locator(".cm-zoom-in").click()
            page.locator(".cm-zoom-in").click()
            page.locator(".cm-n").first.focus()
            page.keyboard.press("0")
            page.wait_for_timeout(200)
            assert page.evaluate(OUTSIDE)[1] == 0
            assert errors == []
        finally:
            chrome.close()
