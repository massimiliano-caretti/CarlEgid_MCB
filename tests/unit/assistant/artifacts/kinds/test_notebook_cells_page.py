"""
The CodiCEBook page's work on whole cells, driven with real keys and clicks in headless Chrome: copy / cut / paste
(C, X, V), merge (Shift+M), split at the cursor (Ctrl+Shift+-), a range of cells (Shift+J, Shift+click), Z and Undo,
line numbers (L), hiding a cell's output / code (O, Shift+O: Jupyter's metadata), the list of keys (H), find and
replace across the cells, the ⋯ menu on a phone in the dark. Every untouched cell keeps its exact bytes.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from engine.assistant.artifacts import kinds

playwright = pytest.importorskip("playwright.sync_api")

GROWTH = Path(__file__).resolve().parents[4] / "fixtures" / "notebooks" / "growth.ipynb"
READY = ("performance.getEntriesByName('codicebook-all-cells').length > 0 && window.CodiCEBook && CodiCEBook.editable"
         " && !!window.CodeMirror6 && !!window.CodiCEBookCells")
IDS = "() => CodiCEBook.model.cells.map((c, i) => CodiCEBook.model.id(i))"
SOURCES = "() => CodiCEBook.model.cells.map((c, i) => CodiCEBook.model.source(i))"
SAVED = "() => JSON.parse(CodiCEBook.model.serialize())"


def _browser(p):
    for options in ({"channel": "chrome"}, {}):
        try:
            return p.chromium.launch(**options)
        except Exception as exc:                              # no browser build installed
            reason = exc
    pytest.skip(f"headless Chrome not available: {reason}")


def _written(tmp_path: Path) -> Path:
    files = kinds.render("notebook", {"notebook.ipynb": GROWTH.read_text(encoding="utf-8")}, "Growth")
    for name, data in files.items():
        target = tmp_path / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    return tmp_path / "index.html"


def _page(p, tmp_path, **options):
    browser = _browser(p)
    page = browser.new_page(locale="en-US", **options)
    errors: list[str] = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.on("console", lambda message: errors.append(message.text) if message.type == "error" else None)
    page.goto(_written(tmp_path / "page").as_uri())
    page.wait_for_function(READY, timeout=20000)
    return browser, page, errors


def _select(page, cell: str):
    page.locator(f'.nb-cell[data-cell="{cell}"] .nb-gutter').click()


def _raw_cells(text: str) -> list[str]:
    """Each cell's exact text in the saved file (the cells are the "cells" list's top-level objects)."""
    data = json.loads(text)
    return [json.dumps(cell, sort_keys=True) for cell in data["cells"]]


def test_copy_cut_paste_merge_split_and_undo(tmp_path):
    original = GROWTH.read_text(encoding="utf-8")
    with playwright.sync_playwright() as p:
        browser, page, errors = _page(p, tmp_path)
        try:
            ids = page.evaluate(IDS)
            _select(page, "c0000002")
            page.keyboard.press("Shift+J")                                     # a range: cells 2 and 3
            assert page.locator(".nb-cell.is-selected").count() == 2
            page.keyboard.press("c")
            _select(page, "c0000005")
            page.keyboard.press("v")                                           # pasted below cell 5
            now = page.evaluate(IDS)
            assert now[:6] == ids[:6] and now[8:] == ids[6:] and len(set(now)) == len(now)   # new ids
            saved = page.evaluate(SAVED)
            assert saved["cells"][6]["outputs"] == json.loads(original)["cells"][2]["outputs"]  # with their outputs
            page.keyboard.press("z")                                           # Z puts them back
            assert page.evaluate(IDS) == ids
            assert page.evaluate("CodiCEBook.model.serialize()") == original   # byte for byte

            _select(page, "c0000003")
            page.keyboard.press("x")                                           # cut, then paste above cell 1
            assert "c0000003" not in page.evaluate(IDS)
            _select(page, "c0000001")
            page.keyboard.press("Shift+V")
            assert page.evaluate(SOURCES)[1].startswith("import pandas")

            _select(page, "c0000001")
            page.locator('.nb-cell[data-cell="c0000002"] .nb-gutter').click(modifiers=["Shift"])   # Shift+click
            page.keyboard.press("Shift+M")                                     # merge 1 and 2
            merged = page.evaluate(SOURCES)[2]
            assert merged.startswith("%matplotlib inline") and "\n\nrate = math.log" in merged
            assert page.evaluate(SAVED)["cells"][2]["outputs"] == []           # a merged code cell's outputs go
            assert page.locator(".nb-toast").inner_text().startswith("2 cells merged")
            page.locator(".nb-toast button").click()                           # Undo from the note
            assert page.evaluate(SOURCES)[3].startswith("rate =") and len(page.evaluate(IDS)) == 8

            page.locator('.nb-cell[data-cell="c0000002"] pre.nb-code').click()  # split at the cursor
            page.keyboard.press("Control+Home")
            page.keyboard.press("ArrowDown")
            page.keyboard.press("Control+Shift+Minus")
            sources = page.evaluate(SOURCES)
            at = page.evaluate(IDS).index("c0000002")
            assert sources[at] == "rate = math.log(counts[-1] / counts[0]) / 3" and sources[at + 1] == "round(rate, 4)"
            assert page.evaluate("CodiCEBook.editing()") == at + 1             # editing the second half
            page.keyboard.press("Escape")
            text = page.evaluate("CodiCEBook.model.serialize()")
            kept = set(_raw_cells(original)) & set(_raw_cells(text))
            assert len(kept) >= 4                                              # the untouched cells as they were
            for cell in ("c0000000", "c0000004", "c0000006", "c0000007"):    # byte for byte in the file
                start = original.index(f'"id": "{cell}"')
                assert original[original.rindex("{", 0, start):start] in text
            assert errors == []
        finally:
            browser.close()


def test_lines_fold_keys_and_find_replace(tmp_path):
    with playwright.sync_playwright() as p:
        browser, page, errors = _page(p, tmp_path)
        try:
            _select(page, "c0000001")
            page.keyboard.press("l")                                           # line numbers
            lines = page.evaluate(SOURCES)[1].count("\n") + 1
            assert page.locator('.nb-cell[data-cell="c0000001"] .nb-ln').inner_text() == "\n".join(map(str, range(1, lines + 1)))
            page.locator('.nb-cell[data-cell="c0000002"] pre.nb-code').click()
            assert page.evaluate("getComputedStyle(document.querySelector('.nb-cm .cm-line'), '::before').content") \
                == "counter(nb-line)"                                          # the editor numbers its lines too
            page.keyboard.press("Escape")
            page.keyboard.press("l")
            assert page.locator(".nb-ln").count() == 0

            _select(page, "c0000003")
            page.keyboard.press("o")                                           # hide the output
            cell = page.locator('.nb-cell[data-cell="c0000003"]')
            assert not cell.locator(".nb-outputs").is_visible() and cell.locator(".nb-fold-out").is_visible()
            assert page.evaluate(SAVED)["cells"][3]["metadata"] == {"jupyter": {"outputs_hidden": True}}
            page.keyboard.press("Shift+O")                                     # and the code
            assert not cell.locator(".nb-input").is_visible()
            cell.locator(".nb-fold-in").click()                                # a click on the bar shows it again
            cell.locator(".nb-fold-out").click()
            assert cell.locator(".nb-input").is_visible() and cell.locator(".nb-outputs").is_visible()
            assert page.evaluate(SAVED)["cells"][3]["metadata"] == {}

            page.keyboard.press("h")                                           # the keys
            assert page.locator(".nb-help").is_visible() and "Merge the selected cells" in page.locator(".nb-help").inner_text()
            page.keyboard.press("Escape")
            assert page.locator(".nb-help").count() == 0

            page.keyboard.press("f")                                           # find across the cells
            page.keyboard.type("counts")
            assert page.locator(".nb-find-count").inner_text() == "1 of 6"
            page.keyboard.press("Enter")
            page.keyboard.press("Enter")
            assert page.locator(".nb-find-count").inner_text() == "3 of 6"
            assert page.evaluate("CodiCEBook.selected()") == 2
            page.locator(".nb-find-with").fill("n")
            page.locator(".nb-find-one").click()                               # replace this one
            assert page.locator(".nb-find-count").inner_text() == "3 of 5"
            page.locator(".nb-find-all").click()                               # and every other
            assert page.locator(".nb-find-count").inner_text() == "No matches"
            assert not any("counts" in text for text in page.evaluate(SOURCES))
            page.locator(".nb-toast button").click()                           # Undo: every cell back
            assert sum(text.count("counts") for text in page.evaluate(SOURCES)) == 5
            page.keyboard.press("Escape")
            assert page.locator(".nb-find").is_hidden()
            assert errors == []
        finally:
            browser.close()


def test_the_cell_menu_on_a_phone_in_the_dark(tmp_path):
    with playwright.sync_playwright() as p:
        browser, page, errors = _page(p, tmp_path, viewport={"width": 390, "height": 800}, color_scheme="dark",
                                      has_touch=True)
        try:
            ids = page.evaluate(IDS)
            page.locator('.nb-cell[data-cell="c0000001"] .nb-gutter').tap()
            page.locator('.nb-cell[data-cell="c0000001"] [data-act="more"]').tap()
            menu = page.locator(".nb-menu")
            box = menu.bounding_box()
            assert box["x"] >= 0 and box["x"] + box["width"] <= 390
            menu.locator("button", has_text="Merge with the cell below").tap()
            assert len(page.evaluate(IDS)) == len(ids) - 1
            page.locator('.nb-cell[data-cell="c0000001"] [data-act="more"]').tap()
            page.locator(".nb-menu button", has_text="Undo").tap()
            assert page.evaluate(IDS) == ids
            page.locator(".nb-keys-all").tap()
            help_box = page.locator(".nb-help").bounding_box()
            assert help_box["x"] >= 0 and help_box["x"] + help_box["width"] <= 390
            surface = page.evaluate("getComputedStyle(document.querySelector('.nb-help')).backgroundColor")
            assert surface != "rgb(255, 255, 255)"
            assert page.evaluate("document.documentElement.scrollWidth") <= 390 and errors == []
        finally:
            browser.close()
