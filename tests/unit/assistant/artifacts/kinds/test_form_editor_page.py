"""
The form kind's in-page editor (assets/form_edit.js on assets/edit_core.js), driven in headless Chrome with real
mouse and keyboard events: a blank form opens ready to type, fields and results are written, a formula is checked as
it is typed (an unknown name, a result that needs itself), renaming a field renames it in the formulas, the form
beside the panel computes live, Save publishes form.md and the published source reads back with no problem.
"""

from __future__ import annotations

import json

import pytest

from engine.assistant.artifacts import kinds
from engine.assistant.artifacts.examples import source
from engine.assistant.artifacts.kinds import form
from engine.assistant.artifacts.kinds.form_text import parse, problems, to_markdown
from tests.support.applice_browser import BRIDGE, browser, render, watch_errors

playwright = pytest.importorskip("playwright.sync_api")


def test_a_blank_form_becomes_a_calculator_with_checked_formulas(tmp_path):
    index = render(tmp_path / "page", "form", kinds.blank("form", "Paint"), "Paint")
    with playwright.sync_playwright() as p:
        chrome = browser(p)
        try:
            page = chrome.new_page(locale="en-US", viewport={"width": 1280, "height": 900})
            errors = watch_errors(page)
            page.add_init_script(BRIDGE)
            page.goto(index.as_uri())
            add = page.get_by_role("button", name="+ Add a field")
            add.wait_for()
            add.click()
            page.keyboard.type("Wall area")                     # the name follows the label: wall_area
            page.locator('[data-k="f0-def"]').fill("20")
            page.get_by_role("button", name="+ Add a field").click()
            page.keyboard.type("Coats")
            page.locator('[data-k="f1-type"]').select_option("slider")
            page.locator('[data-k="f1-def"]').fill("2")
            page.locator('[data-k="f1-max"]').fill("4")
            page.get_by_role("button", name="+ Add a result").click()
            page.keyboard.type("Litres")
            formula = page.locator('[data-k="o0-formula"]')
            formula.click()
            page.keyboard.type("wall_area * coat")
            card = page.locator(".fe-out").first
            assert "Not a field or a result: coat" in card.inner_text()
            assert formula.get_attribute("aria-invalid") == "true"
            page.keyboard.type("s / 10")
            assert formula.get_attribute("aria-invalid") == "false"
            page.locator('[data-k="f0-id"]').fill("area")       # renamed in the formula too
            assert formula.input_value() == "area * coats / 10"
            page.wait_for_timeout(100)
            assert page.locator(".fm .fm-out .fm-value").first.inner_text() == "4"      # computed live: 20 * 2 / 10
            page.locator(".fm #f-coats").fill("4")
            assert page.locator(".fm .fm-out .fm-value").first.inner_text() == "8"
            page.get_by_role("button", name="+ Add a result").click()
            page.keyboard.type("Loop")
            page.locator('[data-k="o1-formula"]').click()
            page.keyboard.type("loop + 1")
            assert "depends on itself" in page.locator(".fe-out").nth(1).inner_text()
            page.get_by_role("button", name="Done").click()       # Done waits for the formula to be right
            assert page.locator(".ce-host").is_visible()
            assert page.evaluate("() => document.activeElement.getAttribute('data-k')") == "o1-formula"
            page.locator(".fe-out").nth(1).get_by_role("button", name="Delete").click()
            page.locator('[data-k="o0-format"]').select_option("integer")
            page.keyboard.press("Control+s")
            page.wait_for_function("() => window.__published.length > 0")
            change = page.evaluate("() => window.__published[0]")
            assert errors == []
        finally:
            chrome.close()
    text = change["files"]["form.md"]
    data = parse(text)
    assert problems(data) == []
    assert [(f["id"], f["label"], f["type"], f["default"]) for f in data["fields"]] == [
        ("area", "Wall area", "number", 20), ("coats", "Coats", "slider", 2)]
    assert data["fields"][1]["max"] == 4
    assert data["outputs"] == [{"id": "litres", "label": "Litres", "formula": "area * coats / 10", "format": "integer"}]
    assert parse(to_markdown(data)) == data
    page_html = kinds.render("form", {"form.md": text}, "Paint")["index.html"].decode()
    assert 'id="f-area"' in page_html
    assert json.loads(kinds.export("form", "json", {"form.md": text}, "Paint").content)["outputs"][0]["id"] == "litres"


def test_editing_the_example_on_a_phone_keeps_the_rest(tmp_path):
    files = dict(source("mortgage_calculator"))
    before = form.load(files)
    index = render(tmp_path / "page", "form", files, "Mortgage")
    with playwright.sync_playwright() as p:
        chrome = browser(p)
        try:
            page = chrome.new_page(locale="en-US", viewport={"width": 390, "height": 800}, has_touch=True)
            errors = watch_errors(page)
            page.add_init_script(BRIDGE)
            page.goto(index.as_uri())
            page.get_by_role("button", name="✎ Edit").tap()
            page.locator('[data-k="f4-def"]').tap()
            page.keyboard.press("Control+a")
            page.keyboard.type("4000")
            page.locator(".fe-card").nth(1).get_by_role("button", name="Move up").tap()
            page.get_by_role("button", name="Save").tap()
            page.wait_for_function("() => window.__published.length > 0")
            change = page.evaluate("() => window.__published[0]")
            assert errors == []
        finally:
            chrome.close()
    after = parse(change["files"]["form.md"])
    assert problems(after) == []
    assert [f["id"] for f in after["fields"]][:2] == ["deposit", "price"]
    assert next(f for f in after["fields"] if f["id"] == "fees")["default"] == 4000
    assert after["outputs"] == before["outputs"]
    rest = lambda fields: [f for f in fields if f["id"] != "fees"]                        # noqa: E731
    assert sorted(rest(after["fields"]), key=lambda f: f["id"]) == sorted(rest(before["fields"]), key=lambda f: f["id"])
