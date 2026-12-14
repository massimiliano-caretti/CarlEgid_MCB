"""
The CodiCEBook page in a real headless Chromium (skipped when none starts): the cells drawn with their mathematics and
stored outputs, no error, one CodeMirror editor moved between cells with IPython's magics coloured as magics, an
edit marks the output it no longer matches, and Save without the bridge (the page opened
alone) downloads the notebook: only the edited cell changes (untouched, the page writes the same bytes).
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from engine.assistant.artifacts import kinds
from engine.formats import ipynb

playwright = pytest.importorskip("playwright.sync_api")

GROWTH = Path(__file__).resolve().parents[4] / "fixtures" / "notebooks" / "growth.ipynb"
READY = ("performance.getEntriesByName('codicebook-all-cells').length > 0 && window.CodiCEBook && CodiCEBook.editable"
         " && !!window.CodeMirror6")


def _browser(p):
    for options in ({}, {"channel": "chrome"}):
        try:
            return p.chromium.launch(**options)
        except Exception as exc:                              # no browser build installed
            reason = exc
    pytest.skip(f"headless Chromium not available: {reason}")


def _written(tmp_path: Path) -> Path:
    files = kinds.render("notebook", {"notebook.ipynb": GROWTH.read_text(encoding="utf-8")}, "Growth")
    for name, data in files.items():
        target = tmp_path / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    return tmp_path / "index.html"


def _saved(page, folder: Path) -> str:
    with page.expect_download() as caught:
        page.keyboard.press("Control+s")
    path = folder / "saved.ipynb"
    caught.value.save_as(path)
    return path.read_text(encoding="utf-8")


def test_the_page_draws_edits_and_saves_the_notebook(tmp_path):
    index = _written(tmp_path / "page")
    with playwright.sync_playwright() as p:
        browser = _browser(p)
        try:
            page = browser.new_page(accept_downloads=True)
            errors = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.goto(index.as_uri())
            page.wait_for_function(READY, timeout=20000)
            assert page.locator(".nb-cell").count() == len(json.loads(GROWTH.read_text("utf-8"))["cells"])
            assert page.locator(".nb-md .katex").count() >= 2                   # inline and display mathematics
            assert page.locator(".nb-out-head").count() >= 4                    # every stored output says so
            untouched = page.evaluate("CodiCEBook.model.serialize()")
            assert untouched == GROWTH.read_text(encoding="utf-8")              # untouched: the same bytes

            page.locator('.nb-cell[data-cell="c0000005"] pre.nb-code').click()          # "!ls data": a magic
            assert page.locator('.nb-cell[data-cell="c0000005"] .cm-magic').inner_text() == "!ls data"
            page.keyboard.press("Escape")
            page.locator('.nb-cell[data-cell="c0000002"] pre.nb-code').click()
            assert page.locator(".cm-editor").count() == 1                      # one editor, moved between cells
            page.keyboard.press("End")
            page.keyboard.type(" * 2")
            page.keyboard.press("Escape")
            assert page.locator(".cm-editor").count() == 0
            assert page.locator('.nb-cell[data-cell="c0000002"].is-stale').count() == 1
            text = _saved(page, tmp_path)
            data = json.loads(GROWTH.read_text("utf-8"))
            data["cells"][2]["source"] = ipynb.source_lines(ipynb.source_text(data["cells"][2]) + " * 2")
            assert text == ipynb.dumps(data)                                    # Jupyter's layout, the rest untouched
            assert errors == []
        finally:
            browser.close()
