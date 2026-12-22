"""The spreadsheet's charts driven with real keys and clicks (sheet_chart.js, sheet_chart_draw.js): Insert chart takes
the table around the selected cell, a type picker of thumbnails moved with the arrow keys, the series by their
headers, a title written from them; the chart floats over the sheet, follows its cells, moves and resizes from the
keyboard, is deleted and brought back by undo, saved into sheet.json and exported as a real .xlsx chart; its text
reads in both themes, and the panel fits a phone."""

from __future__ import annotations

import io
import json

import pytest

from engine.assistant.artifacts.kinds import spreadsheet
from tests.unit.assistant.artifacts.kinds.page_driver import browser, opened, published

READY = "window.CarlEgidSheet && document.querySelector('.grid-wrap .c')"
SALES = {"sheets": [{"name": "Sales", "cells": {
    "A1": {"v": "Month", "b": True}, "B1": {"v": "North", "b": True}, "C1": {"v": "South", "b": True},
    **{f"A{r}": {"v": m} for r, m in zip(range(2, 8), ("Jan", "Feb", "Mar", "Apr", "May", "Jun"))},
    **{f"B{r}": {"v": v} for r, v in zip(range(2, 8), (120, 135, 98, 160, 172, 150))},
    **{f"C{r}": {"v": v} for r, v in zip(range(2, 8), (80, 95, 110, 105, 130, 142))}}}], "active": 0}
# the contrast of SVG text (its fill) against the chart box behind it
SVG_RATIO = """(selector) => {
  const cv = document.createElement('canvas'); cv.width = cv.height = 1; const cx = cv.getContext('2d');
  const rgb = (c) => { cx.clearRect(0, 0, 1, 1); cx.fillStyle = '#000'; cx.fillStyle = c; cx.fillRect(0, 0, 1, 1);
    return [...cx.getImageData(0, 0, 1, 1).data]; };
  const lum = (c) => { const [r, g, b] = c.slice(0, 3).map(v => { v /= 255; return v <= .03928 ? v / 12.92 : ((v + .055) / 1.055) ** 2.4; });
    return .2126 * r + .7152 * g + .0722 * b; };
  return [...document.querySelectorAll(selector)].map((e) => {
    let back = e.closest('.sh-chart, .ch-preview');
    const a = lum(rgb(getComputedStyle(e).fill)), b = lum(rgb(getComputedStyle(back).backgroundColor));
    return (Math.max(a, b) + .05) / (Math.min(a, b) + .05);
  });
}"""


def _goto(page, ref):
    page.locator(".name-box").click()
    page.locator(".name-box").fill(ref)
    page.keyboard.press("Enter")


def _charts(page):
    return page.evaluate("JSON.parse(JSON.stringify(CarlEgidSheet.sheet().charts || []))")


def test_insert_move_resize_edit_delete_and_save_a_chart(tmp_path):
    with opened(tmp_path, "spreadsheet", {"sheet.json": json.dumps(SALES)}, "Sales") as (page, errors):
        page.wait_for_function(READY, timeout=20000)
        _goto(page, "B3")                                            # one cell: the table around it is charted
        page.locator('[data-act="chart"]').click()
        panel = page.locator(".sh-panel")
        page.wait_for_function("document.activeElement.closest('.sh-panel') !== null")    # loaded on demand, focused
        assert panel.locator("input").first.input_value() == "A1:C7"
        assert panel.get_by_label("Title").input_value() == "North and South"           # written from the headers
        assert panel.locator(".ch-type").count() == 6 and panel.locator(".ch-type svg rect, .ch-type svg path").count() > 20
        panel.locator('.ch-type[aria-checked="true"]').focus()
        page.keyboard.press("ArrowRight")                            # the radio group moves with the arrow keys
        assert panel.locator('.ch-type[aria-checked="true"]').get_attribute("data-type") == "barh"
        assert page.evaluate("document.activeElement.dataset.type") == "barh"
        panel.get_by_role("checkbox", name="South").uncheck()        # one series: the title follows it
        assert panel.get_by_label("Title").input_value() == "North · Month"
        assert panel.locator(".ch-preview svg path").count() >= 6
        panel.get_by_role("button", name="Insert").click()
        assert _charts(page) == [{"type": "barh", "range": "A1:C7", "w": 480, "h": 300, "series": ["B"],
                                  "title": "North · Month", "at": "E1"}]
        assert page.evaluate("document.activeElement.classList.contains('sh-chart')")     # the new chart has the focus
        chart = page.locator(".sh-chart")
        assert chart.get_attribute("aria-label") == "North · Month" and chart.get_attribute("role") == "img"
        page.keyboard.press("ArrowRight")
        page.keyboard.press("ArrowDown")
        page.keyboard.press("Shift+ArrowRight")
        page.keyboard.press("Shift+ArrowDown")
        moved = _charts(page)[0]
        assert (moved["at"], moved["w"], moved["h"]) == ("F2", 500, 320)
        assert page.evaluate("document.activeElement.classList.contains('sh-chart')")     # still focused after a redraw
        page.keyboard.press("Enter")                                 # Enter edits it
        panel.get_by_role("button", name="Update").wait_for()
        page.keyboard.press("Escape")
        _goto(page, "B5")
        page.keyboard.type("500")
        page.keyboard.press("Enter")                                 # the chart follows its cells
        assert "North · Apr: 500" in page.locator(".sh-chart svg").inner_html()
        page.locator(".sh-chart").focus()
        page.keyboard.press("Delete")
        assert _charts(page) == [] and page.evaluate("document.activeElement.classList.contains('grid-wrap')")
        page.keyboard.press("Control+z")
        assert len(_charts(page)) == 1 and page.locator(".sh-chart").count() == 1
        box = page.locator(".sh-chart").bounding_box()               # dragged by the mouse onto another cell
        page.mouse.move(box["x"] + 100, box["y"] + 100)
        page.mouse.down()
        page.mouse.move(box["x"] + 310, box["y"] + 152, steps=6)
        page.mouse.up()
        assert _charts(page)[0]["at"] == "H4"
        page.keyboard.press("Control+s")
        page.wait_for_function("window.__log.publish.length > 0")
        saved = json.loads(published(page, "sheet.json"))
        assert errors == []
    chart = saved["sheets"][0]["charts"][0]
    assert {key: chart[key] for key in ("type", "series", "title", "at", "w", "h")} == {
        "type": "barh", "series": ["B"], "title": "North · Month", "at": "H4", "w": 500, "h": 320}
    openpyxl = pytest.importorskip("openpyxl")
    result = spreadsheet.EXPORTS["xlsx"].run({"sheet.json": json.dumps(saved).encode()}, "Sales")
    made = openpyxl.load_workbook(io.BytesIO(result.content))["Sales"]._charts
    assert len(made) == 1 and made[0].type == "bar" and len(made[0].series) == 1
    assert made[0].series[0].val.numRef.f.endswith("$B$2:$B$7")


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_chart_text_reads_in_both_themes(tmp_path, scheme):
    book = json.loads(json.dumps(SALES))
    book["sheets"][0]["charts"] = [{"type": "bar", "range": "A1:C7", "title": "Sales", "at": "E2", "w": 420, "h": 260},
                                   {"type": "pie", "range": "A1:B7", "at": "E16", "w": 360, "h": 260}]
    with opened(tmp_path, "spreadsheet", {"sheet.json": json.dumps(book)}, "Sales", color_scheme=scheme) as (page, errors):
        page.wait_for_function(READY + " && document.querySelector('.sh-chart text')", timeout=20000)
        ratios = page.evaluate(SVG_RATIO, ".sh-chart text")
        assert len(ratios) > 12 and min(ratios) >= 4.5, ratios
        legend = page.locator(".sh-chart").nth(1).inner_text()          # a pie's shares, every slice (two lines)
        assert "Jan 14%" in legend and "Jun 18%" in legend
        assert errors == []


def test_the_chart_panel_fits_a_phone(tmp_path):
    with opened(tmp_path, "spreadsheet", {"sheet.json": json.dumps(SALES)}, "Sales", width=390, height=820) as (page, errors):
        page.wait_for_function(READY, timeout=20000)
        page.evaluate("CarlEgidSheet.select(1, 1)")
        page.locator('[data-act="more"]').click()
        page.locator('[data-act="chart"]').click()
        panel = page.locator(".sh-panel")
        panel.get_by_role("button", name="Insert").wait_for()           # the tools are loaded on first use
        box = panel.bounding_box()
        assert box["x"] >= 0 and box["x"] + box["width"] <= 390
        insert = panel.get_by_role("button", name="Insert")
        insert_box = insert.bounding_box()                           # the action stays in sight (a sticky footer)
        assert insert_box["y"] + insert_box["height"] <= box["y"] + box["height"] + 1
        insert.click()
        assert len(_charts(page)) == 1
        assert errors == []


def test_the_html_export_opened_alone_has_its_tools_in_the_reader_language(tmp_path):
    """The editing tools are a file loaded on first use; the .html export carries them inline, translated."""
    playwright = pytest.importorskip("playwright.sync_api")
    alone = tmp_path / "Sales.html"
    alone.write_bytes(spreadsheet.EXPORTS["html"].run({"sheet.json": json.dumps(SALES)}, "Sales").content)
    with playwright.sync_playwright() as p:
        chrome = browser(p)
        try:
            page = chrome.new_context(locale="it-IT").new_page()
            errors: list[str] = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            fetched: list[str] = []
            page.on("request", lambda request: fetched.append(request.url))
            page.goto(alone.as_uri())
            page.wait_for_function(READY, timeout=20000)
            page.evaluate("CarlEgidSheet.select(1, 1)")
            page.locator('[data-act="chart"]').click()
            panel = page.locator(".sh-panel")
            panel.get_by_role("button", name="Inserisci").wait_for()
            assert panel.get_by_label("Intervallo dati").input_value() == "A1:C7"
            page.keyboard.press("Escape")
            page.locator('[data-act="cf"]').click()
            assert panel.get_by_role("button", name="Aggiungi regola").is_visible()
            assert errors == [] and [url for url in fetched if "_vendor" in url] == []
        finally:
            chrome.close()
