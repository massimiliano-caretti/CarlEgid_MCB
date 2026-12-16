"""
The dashboard kind's in-page editor (assets/dashboard_edit.js on assets/edit_core.js), driven in headless Chrome with
real mouse, keyboard and touch events: a blank dashboard opens with its data grid ready to type, cells copied from a
spreadsheet are pasted in, a column renamed follows into the charts, a chart's type and series change, a KPI and a
filter are added, the charts beside the panel are drawn again as you type, undo / redo work, Save publishes
dashboard.json and the CSV that changed, and the published source validates and renders the same; a reader gets no
editor; a dashboard fed by a connector edits only its layout and keeps its sources.
"""

from __future__ import annotations

import json

import pytest

from engine.assistant.artifacts import kinds
from engine.assistant.artifacts.examples import source
from engine.assistant.artifacts.kinds import dashboard
from engine.assistant.artifacts.kinds.dashboard_data import read_rows
from tests.support.applice_browser import BRIDGE, browser, render, watch_errors

playwright = pytest.importorskip("playwright.sync_api")
READER = BRIDGE.replace('role: "owner"', 'role: "viewer"')


def _published(page) -> dict:
    page.wait_for_function("window.__published.length > 0")
    return page.evaluate("window.__published[window.__published.length - 1]")


def _type_over(page, text: str) -> None:
    page.keyboard.press("Control+a")
    page.keyboard.type(text)


def test_a_blank_dashboard_is_filled_pasted_charted_and_saved(tmp_path):
    index = render(tmp_path / "page", "dashboard", kinds.blank("dashboard", "Sales"), "Sales")
    with playwright.sync_playwright() as p:
        chrome = browser(p)
        try:
            context = chrome.new_context(locale="en-US", viewport={"width": 1280, "height": 900})
            context.grant_permissions(["clipboard-read", "clipboard-write"])
            page = context.new_page()
            errors = watch_errors(page)
            page.add_init_script(BRIDGE)
            page.goto(index.as_uri())
            first = page.locator('[data-k="t0-r0-c0"]')
            first.wait_for()
            assert page.evaluate("document.activeElement.getAttribute('data-k')") == "t0-r0-c0"   # ready to type
            _type_over(page, "North")
            page.keyboard.press("Tab")
            _type_over(page, "12")
            page.keyboard.press("Enter")                       # the cell below
            assert page.evaluate("document.activeElement.getAttribute('data-k')") == "t0-r1-c1"
            _type_over(page, "4")
            page.locator('[data-k="t0-r1-c0"]').click()
            _type_over(page, "South")
            page.locator('[data-k="t0-r2-c0"]').click()
            _type_over(page, "East")
            page.locator('[data-k="t0-r2-c1"]').click()
            _type_over(page, "7")
            page.keyboard.press("Enter")                       # under the last row: a new row
            assert page.evaluate("document.activeElement.getAttribute('data-k')") == "t0-r3-c1"
            page.evaluate("navigator.clipboard.writeText('West\\t9\\nCentre\\t3\\n')")
            page.locator('[data-k="t0-r3-c0"]').click()       # the pasted cells fill it and make a fifth row
            page.keyboard.press("Control+v")
            assert page.locator('[data-k="t0-r4-c0"]').input_value() == "Centre"
            page.locator('[data-k="t0-h1"]').click()           # the column renamed: the charts follow
            _type_over(page, "Revenue")
            page.get_by_role("button", name="+ Add a column").click()
            _type_over(page, "Target")
            for row, value in enumerate(["10", "5", "8", "8", "4"]):
                page.locator(f'[data-k="t0-r{row}-c2"]').click()
                page.keyboard.type(value)
            page.locator('[data-k="c0-type"]').select_option("line")
            page.get_by_role("checkbox", name="Target").first.click()
            page.get_by_role("button", name="+ Add a KPI").click()
            page.keyboard.type("Total revenue")
            page.locator('[data-k="c2-unit"]').fill("k€")
            page.get_by_role("button", name="+ Add a filter").click()
            page.locator('[data-k="f0-column"]').select_option("Label")
            page.wait_for_timeout(100)
            assert page.locator(".kpis .kpi-value").inner_text().startswith("35")       # 12 + 4 + 7 + 9 + 3, live
            assert page.locator('.grid figure[data-chart="0"] path.line').count() == 2
            assert page.locator(".dash-toolbar select").count() == 1                  # the filter, live
            page.keyboard.press("Control+z")                   # undo, redo: the filter's column
            assert page.locator('[data-k="f0-column"]').input_value() == ""
            page.keyboard.press("Control+y")
            assert page.locator('[data-k="f0-column"]').input_value() == "Label"
            page.keyboard.press("Control+s")
            change = _published(page)
            page.get_by_role("button", name="Done").click()
            assert errors == []
        finally:
            chrome.close()
    sent = change["files"]
    assert set(sent) == {"dashboard.json", "data.csv"}
    spec = json.loads(sent["dashboard.json"])
    assert [chart["type"] for chart in spec["charts"]] == ["line", "table", "kpi"]
    assert spec["charts"][0]["y"] == ["Revenue", "Target"] and spec["charts"][2] == {
        "type": "kpi", "title": "Total revenue", "data": "data.csv", "y": "Revenue", "agg": "sum", "unit": "k€"}
    assert spec["filters"] == [{"type": "category", "column": "Label"}]
    rows = read_rows(sent["data.csv"], "data.csv")
    assert [(row["Label"], row["Revenue"], row["Target"]) for row in rows] == [
        ("North", 12, 10), ("South", 4, 5), ("East", 7, 8), ("West", 9, 8), ("Centre", 3, 4)]
    published = {"dashboard.json": sent["dashboard.json"], "data.csv": sent["data.csv"]}
    assert dashboard.validate(published) == []
    again = kinds.render("dashboard", published, "Sales")["index.html"].decode()
    assert "Total revenue" in again and "Centre" in again
    exported = kinds.export("dashboard", "csv", published, "Sales")
    assert exported.ok and exported.content.decode().startswith("Label,Revenue,Target")


def test_a_reader_gets_no_editor_and_a_phone_edits_the_example_by_touch(tmp_path):
    index = render(tmp_path / "page", "dashboard", dict(source("home_budget")), "Household budget")
    with playwright.sync_playwright() as p:
        chrome = browser(p)
        try:
            reader = chrome.new_page(locale="en-US", viewport={"width": 390, "height": 800})
            reader.add_init_script(READER)
            loaded = []
            reader.on("request", lambda request: loaded.append(request.url))
            reader.goto(index.as_uri())
            reader.wait_for_timeout(400)
            assert reader.locator(".ce-bar").count() == 0
            assert not any("_build/" in url for url in loaded)
            page = chrome.new_page(locale="en-US", viewport={"width": 390, "height": 800}, has_touch=True)
            errors = watch_errors(page)
            page.add_init_script(BRIDGE)
            page.goto(index.as_uri())
            page.get_by_role("button", name="✎ Edit").tap()
            page.locator('[data-k="t0-r0-c1"]').tap()          # june.csv, Rent
            _type_over(page, "1250")
            page.get_by_role("button", name="Delete the row 7").tap()
            page.get_by_role("button", name="Save").tap()
            change = _published(page)
            page.get_by_role("button", name="Done").tap()
            page.wait_for_timeout(100)
            assert page.locator('.data-view[aria-label="june.csv"] tbody tr').count() == 6        # drawn again
            assert errors == []
        finally:
            chrome.close()
    sent = change["files"]
    assert set(sent) == {"dashboard.json", "june.csv"}                 # months.csv did not change: not sent
    assert json.loads(sent["dashboard.json"]) == json.loads(source("home_budget")["dashboard.json"])
    rows = read_rows(sent["june.csv"], "june.csv")
    assert rows[0] == {"category": "Rent", "amount": 1250} and len(rows) == 6


def test_a_dashboard_fed_by_a_connector_edits_its_layout_and_keeps_its_sources(tmp_path):
    spec = {"title": "Tasks", "refresh": 300,
            "sources": [{"id": "tasks", "connector": "todoist", "operation": "list_tasks", "args": {"filter": "today"}}],
            "charts": [{"type": "bar", "title": "By project", "source": "tasks", "x": "project", "agg": "count"}]}
    index = render(tmp_path / "page", "dashboard", {"dashboard.json": json.dumps(spec)}, "Tasks")
    with playwright.sync_playwright() as p:
        chrome = browser(p)
        try:
            page = chrome.new_page(locale="en-US", viewport={"width": 1280, "height": 800})
            errors = watch_errors(page)
            page.add_init_script(BRIDGE)
            page.goto(index.as_uri())
            page.get_by_role("button", name="✎ Edit").click()
            assert page.locator(".de-note").is_visible()
            assert "Live source: tasks" in page.locator(".de-live").inner_text()
            page.locator('[data-k="c0-title"]').fill("Tasks by project")
            page.locator('[data-k="c0-type"]').select_option("pie")
            page.keyboard.press("Control+s")
            change = _published(page)
            assert errors == []
        finally:
            chrome.close()
    sent = change["files"]
    assert set(sent) == {"dashboard.json"}
    saved = json.loads(sent["dashboard.json"])
    assert saved["sources"] == spec["sources"] and saved["refresh"] == 300
    assert saved["charts"] == [{"type": "pie", "title": "Tasks by project", "source": "tasks", "x": "project",
                                "agg": "count"}]
    assert dashboard.validate(sent) == []
