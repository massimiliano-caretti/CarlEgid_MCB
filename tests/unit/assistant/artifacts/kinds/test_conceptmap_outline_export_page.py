"""
The concept map downloaded as text from its download menu (assets/conceptmap_tools.js outline): a Markdown outline
(the root a "# " heading, every idea a "- " line two spaces deeper than its parent) that reads back
(kinds/conceptmap_text.parse) as the same tree, and plain text (one idea a line, a tab deeper than its parent); the
whole map, folded branches included, for every viewer; keyboard reachable, readable in the dark, on a phone.
"""

from __future__ import annotations

import json

import pytest

from engine.assistant.artifacts.examples import BY_NAME, source
from engine.assistant.artifacts.kinds.conceptmap_text import parse
from tests.support.applice_browser import BRIDGE, browser, render, watch_errors

playwright = pytest.importorskip("playwright.sync_api")
READER = BRIDGE.replace('role: "owner"', 'role: "viewer"')


@pytest.fixture
def index(tmp_path):
    example = BY_NAME["water_cycle_map"]
    return render(tmp_path / "page", example.kind, source(example.name), example.title)


def _texts(node):
    return [node["text"], [_texts(child) for child in node["children"]]]


def _contrast(page, button) -> float:
    return button.evaluate("""n => {
      const rgb = (c) => c.match(/[\\d.]+/g).slice(0, 3).map(Number);
      const lum = (c) => { const v = rgb(c).map((x) => { x /= 255; return x <= 0.03928 ? x / 12.92 : Math.pow((x + 0.055) / 1.055, 2.4); });
        return 0.2126 * v[0] + 0.7152 * v[1] + 0.0722 * v[2]; };
      const a = lum(getComputedStyle(n).color), b = lum(getComputedStyle(n.closest('.cm-menu')).backgroundColor);
      return (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05); }""")


def test_the_whole_map_downloads_as_a_markdown_outline_and_plain_text(index):
    with playwright.sync_playwright() as p:
        chrome = browser(p)
        try:
            context = chrome.new_context(viewport={"width": 1280, "height": 820}, accept_downloads=True, locale="en-US")
            page = context.new_page()
            errors = watch_errors(page)
            page.add_init_script(READER)                              # a reader downloads it too
            page.goto(index.as_uri())
            page.wait_for_selector(".cm-n")
            tree = json.loads(page.evaluate("() => JSON.stringify(window.CarlEgidMap.data.root)"))
            page.locator(".cm-close-all").click()                     # folded on screen, whole in the file
            page.locator(".cm-export summary").focus()                # the keyboard: Enter opens, Tab reaches it
            page.keyboard.press("Enter")
            for _ in range(3):
                page.keyboard.press("Tab")
            focused = page.evaluate("document.activeElement.dataset.export")
            assert focused == "md"
            heights = page.locator(".cm-menu button span").evaluate_all("s => s.map(n => n.getBoundingClientRect().height)")
            assert len(heights) == 4 and max(heights) < 30            # every choice on one line, none overlapping
            with page.expect_download() as caught:
                page.keyboard.press("Enter")
            assert caught.value.suggested_filename.endswith(".md")
            markdown = open(caught.value.path(), encoding="utf-8").read()
            lines = markdown.splitlines()
            assert lines[0] == f"# {tree['text']}" and lines[1] == "" and lines[2].startswith("- ")
            assert any(line.startswith("  - ") for line in lines)
            assert _texts(parse(markdown)["root"]) == _texts(tree)    # reads back as the same tree
            assert not page.locator(".cm-export").evaluate("n => n.open")

            page.locator(".cm-export summary").click()
            with page.expect_download() as caught:
                page.locator('[data-export="txt"]').click()
            assert caught.value.suggested_filename.endswith(".txt")
            text = open(caught.value.path(), encoding="utf-8").read()
            got = []
            for line in text.splitlines()[1:]:
                depth = len(line) - len(line.lstrip("\t"))
                got.append((depth, line.strip()))
            want = []

            def walk(node, depth):
                for child in node["children"]:
                    want.append((depth, child["text"]))
                    walk(child, depth + 1)
            walk(tree, 1)
            assert text.splitlines()[0] == tree["text"] and got == want and "- " not in text
            assert errors == []
        finally:
            chrome.close()


def test_the_text_downloads_on_a_phone_in_the_dark(index):
    with playwright.sync_playwright() as p:
        chrome = browser(p)
        try:
            page = chrome.new_page(locale="it-IT", viewport={"width": 390, "height": 800}, has_touch=True,
                                   color_scheme="dark", accept_downloads=True)
            errors = watch_errors(page)
            page.add_init_script(BRIDGE)
            page.goto(index.as_uri())
            page.wait_for_selector(".cm-n")
            page.locator(".cm-export summary").tap()
            for kind, label in (("md", "Scarica come schema Markdown"), ("txt", "Scarica come testo semplice")):
                button = page.locator(f'[data-export="{kind}"]')
                assert button.inner_text().strip() == label
                box = button.bounding_box()
                assert box["x"] >= 0 and box["x"] + box["width"] <= 390
                assert button.evaluate("n => n.scrollWidth <= n.clientWidth + 1")   # the label fits its button
                assert _contrast(page, button) >= 4.5
            with page.expect_download() as caught:
                page.locator('[data-export="md"]').tap()
            assert caught.value.suggested_filename.endswith(".md")
            assert errors == []
        finally:
            chrome.close()
