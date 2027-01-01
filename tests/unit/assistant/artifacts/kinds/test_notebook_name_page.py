"""A new CodiCEBook asks for its name at the first Save by hand (notebook_life.js); the autosave never asks."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from engine.assistant.artifacts import kinds
from engine.assistant.artifacts.kinds import notebook

playwright = pytest.importorskip("playwright.sync_api")

READY = "window.CodiCEBook && CodiCEBook.editable && performance.getEntriesByName('codicebook-all-cells').length > 0"
BRIDGE = """window.carlegid = { sent: [], capabilities: function () { return Promise.resolve({ role: "owner" }); },
  publish: function (change) {
  window.carlegid.sent.push(JSON.parse(JSON.stringify(change)));
  return Promise.resolve({ version: window.carlegid.sent.length + 1 }); } };"""


def _browser(p):
    for options in ({}, {"channel": "chrome"}):
        try:
            return p.chromium.launch(**options)
        except Exception as exc:                              # no browser build installed
            reason = exc
    pytest.skip(f"headless Chromium not available: {reason}")


def _page(folder: Path, files: dict[str, str], title: str) -> Path:
    for name, data in kinds.render("notebook", files, title).items():
        target = folder / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    return folder / "index.html"


def test_the_blank_notebook_is_marked_as_not_named():
    data = json.loads(notebook.blank()[notebook.ENTRY])
    assert data["metadata"][notebook.UNTITLED_KEY] is True
    assert data["metadata"]["kernelspec"]["language"] == "python"


def test_the_first_save_asks_for_the_name_then_never_again(tmp_path):
    index = _page(tmp_path / "page", notebook.blank(), "Untitled CodiCEBook")
    with playwright.sync_playwright() as p:
        browser = _browser(p)
        try:
            page = browser.new_page()
            errors = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.add_init_script(BRIDGE)
            page.goto(index.as_uri())
            page.wait_for_function(READY, timeout=20000)
            page.evaluate("CodiCEBook.model.setSource(0, '# Growth of a culture\\n\\nNotes'); "
                          "CodiCEBook.model.setType(0, 'markdown'); CodiCEBook.emit('changed')")
            page.keyboard.press("Control+s")
            card = page.locator(".nb-name-card")
            card.wait_for(timeout=5000)
            assert page.locator(".nb-name-card input").input_value() == "Growth of a culture"
            assert "Growth_of_a_culture.ipynb" in page.locator(".nb-name-file").inner_text()
            assert ".ipynb" in page.locator(".nb-name-note").inner_text()
            page.keyboard.press("Escape")                                       # cancel: nothing sent
            assert page.locator(".nb-name").count() == 0
            assert page.evaluate("window.carlegid.sent.length") == 0

            page.locator('[data-act="save"]').click()
            page.locator(".nb-name-card input").fill("  My   growth  ")
            page.locator(".nb-name-card button.primary").click()
            page.wait_for_function("window.carlegid.sent.length === 1", timeout=5000)
            sent = page.evaluate("window.carlegid.sent[0]")
            assert sent["title"] == "My growth"
            saved = json.loads(sent["files"]["notebook.ipynb"])
            assert notebook.UNTITLED_KEY not in saved["metadata"]                # named: the mark is gone
            assert page.locator(".nb-top h1").inner_text() == "My growth"

            page.evaluate("CodiCEBook.model.setSource(0, '# Growth\\n\\nMore'); CodiCEBook.emit('changed')")
            page.keyboard.press("Control+s")
            page.wait_for_function("window.carlegid.sent.length === 2", timeout=5000)
            assert page.locator(".nb-name").count() == 0                        # asked once only
            assert "title" not in page.evaluate("window.carlegid.sent[1]")
            assert errors == []
        finally:
            browser.close()


def test_a_named_notebook_saves_without_asking(tmp_path):
    files = {notebook.ENTRY: notebook.blank()[notebook.ENTRY].replace(f'"{notebook.UNTITLED_KEY}": true', '"x": 1')}
    assert notebook.UNTITLED_KEY not in files[notebook.ENTRY]
    index = _page(tmp_path / "page", files, "Growth")
    with playwright.sync_playwright() as p:
        browser = _browser(p)
        try:
            page = browser.new_page()
            page.add_init_script(BRIDGE)
            page.goto(index.as_uri())
            page.wait_for_function(READY, timeout=20000)
            page.evaluate("CodiCEBook.model.setSource(0, 'x = 1'); CodiCEBook.emit('changed')")
            page.keyboard.press("Control+s")
            page.wait_for_function("window.carlegid.sent.length === 1", timeout=5000)
            assert page.locator(".nb-name").count() == 0
        finally:
            browser.close()


def test_stored_outputs_are_not_labelled_as_saved(tmp_path):
    """An output kept in the file says 'stored output [n]' ('Output memorizzato [n]'), not 'saved'."""
    from tests.unit.assistant.artifacts.kinds.page_driver import opened

    growth = Path(__file__).resolve().parents[4] / "fixtures" / "notebooks" / "growth.ipynb"
    files = {notebook.ENTRY: growth.read_text(encoding="utf-8")}
    with opened(tmp_path, "notebook", files, "Growth", locale="it-IT") as (page, errors):
        page.wait_for_function(READY, timeout=20000)
        heads = page.locator(".nb-out-head").all_text_contents()             # CSS writes it in capitals
        assert heads and all(head.startswith("Output memorizzato [") for head in heads), heads
        assert errors == []
