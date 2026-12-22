"""The spreadsheet's conditional formatting editor driven with real keys and clicks (sheet_cf.js): the rule being
written is drawn on the sheet while it is written and dropped when the panel closes, a style preset, Add rule, a rule
edited and updated in place, a three-colour scale and a coloured data bar, a rule deleted and brought back by undo;
saved into sheet.json and exported as real .xlsx conditional formats; the cells' text reads on every fill."""

from __future__ import annotations

import io
import json
import re

import pytest

from engine.assistant.artifacts.kinds import spreadsheet
from tests.unit.assistant.artifacts.kinds.page_driver import opened, published

READY = "window.CarlEgidSheet && document.querySelector('.grid-wrap .c')"
SCORES = {"sheets": [{"name": "Scores", "cells": {
    "A1": {"v": "Name"}, "B1": {"v": "Score"}, "C1": {"v": "Hours"},
    **{f"A{r}": {"v": n} for r, n in zip(range(2, 8), ("Ada", "Bo", "Cy", "Di", "Ed", "Flo"))},
    **{f"B{r}": {"v": v} for r, v in zip(range(2, 8), (91, 47, 78, 64, 88, 52))},
    **{f"C{r}": {"v": v} for r, v in zip(range(2, 8), (3, 9, 5, 12, 7, 1))}}}], "active": 0}
# the contrast of each coloured cell's text on its own fill
CELL_RATIO = """() => {
  const cv = document.createElement('canvas'); cv.width = cv.height = 1; const cx = cv.getContext('2d');
  const rgb = (c) => { cx.clearRect(0, 0, 1, 1); cx.fillStyle = '#000'; cx.fillStyle = c; cx.fillRect(0, 0, 1, 1);
    return [...cx.getImageData(0, 0, 1, 1).data]; };
  const lum = (c) => { const [r, g, b] = c.slice(0, 3).map(v => { v /= 255; return v <= .03928 ? v / 12.92 : ((v + .055) / 1.055) ** 2.4; });
    return .2126 * r + .7152 * g + .0722 * b; };
  return [...document.querySelectorAll('.rg.main-c .c[style*="background"]')].map((e) => {
    const a = lum(rgb(getComputedStyle(e).color)), b = lum(rgb(getComputedStyle(e).backgroundColor));
    return (Math.max(a, b) + .05) / (Math.min(a, b) + .05);
  });
}"""


def _goto(page, ref):
    page.locator(".name-box").click()
    page.locator(".name-box").fill(ref)
    page.keyboard.press("Enter")


def _fill(page, text):
    """The background of the body cell showing `text`."""
    cell = page.locator(".rg.main-c .c", has_text=re.compile(f"^{re.escape(text)}$"))
    return cell.first.evaluate("e => getComputedStyle(e).backgroundColor")


def _rules(page):
    return page.evaluate("JSON.parse(JSON.stringify(CarlEgidSheet.sheet().cf || []))")


def test_write_preview_edit_and_save_rules(tmp_path):
    with opened(tmp_path, "spreadsheet", {"sheet.json": json.dumps(SCORES)}, "Scores") as (page, errors):
        page.wait_for_function(READY, timeout=20000)
        plain = _fill(page, "91")
        _goto(page, "B2:B7")
        page.locator('[data-act="cf"]').click()
        panel = page.locator(".sh-panel")
        page.wait_for_function("document.activeElement.closest('.sh-panel') !== null")   # loaded on demand, focused
        assert panel.get_by_label("Apply to range").input_value() == "B2:B7"
        panel.get_by_label("Value").fill("80")                        # drawn while written, nothing kept yet
        assert _fill(page, "91") == "rgb(251, 227, 214)" and _fill(page, "88") == "rgb(251, 227, 214)"
        assert _fill(page, "78") == plain and _rules(page) == []
        page.keyboard.press("Escape")                                 # closed: the preview goes with it
        assert _fill(page, "91") == plain
        page.locator('[data-act="cf"]').click()
        panel.get_by_label("Value").fill("80")
        panel.get_by_role("button", name="Style 1").click()           # a preset: green fill, dark green text
        assert _fill(page, "91") == "rgb(200, 240, 216)"
        panel.get_by_role("checkbox", name="Bold").check()
        panel.get_by_role("button", name="Add rule").click()
        assert _rules(page) == [{"range": "B2:B7", "type": "gt", "value": 80, "fill": "#c8f0d8", "color": "#14532d", "b": True}]
        assert "B2:B7 · Greater than 80" in panel.locator(".list").inner_text()
        panel.get_by_role("button", name="Edit · B2:B7 · Greater than 80").click()      # edited in place
        assert panel.get_by_role("button", name="Update").is_visible()
        panel.get_by_label("Format cells if").select_option("between")
        panel.get_by_label("Value").fill("50")
        panel.get_by_label("and").fill("70")
        assert _fill(page, "64") == "rgb(200, 240, 216)" and _fill(page, "91") == plain   # the edit previewed alone
        panel.get_by_role("button", name="Update").click()
        assert _rules(page)[0]["type"] == "between" and (_rules(page)[0]["value"], _rules(page)[0]["value2"]) == (50, 70)
        panel.get_by_label("Apply to range").fill("C2:C7")            # a three-colour scale from a preset
        panel.get_by_label("Format cells if").select_option("scale")
        panel.get_by_role("button", name="Colour scale 3").click()
        panel.get_by_role("button", name="Add rule").click()
        assert _rules(page)[1] == {"range": "C2:C7", "type": "scale", "colors": ["#57bb8a", "#ffd666", "#e67c73"]}
        assert _fill(page, "12") == "rgb(230, 124, 115)" and _fill(page, "1") == "rgb(87, 187, 138)"
        panel.get_by_label("Apply to range").fill("B2:B7")
        panel.get_by_label("Format cells if").select_option("bar")
        panel.get_by_role("button", name="Colour 2").click()
        panel.get_by_role("button", name="Add rule").click()
        assert _rules(page)[2] == {"range": "B2:B7", "type": "bar", "color": "#2a78d6"}
        assert page.locator(".rg.main-c .c .bar").count() == 6
        panel.get_by_role("button", name="Delete · B2:B7 · Data bar").click()
        assert len(_rules(page)) == 2 and page.locator(".rg.main-c .c .bar").count() == 0
        page.keyboard.press("Escape")
        page.locator(".grid-wrap").focus()
        page.keyboard.press("Control+z")                              # the deleted rule comes back
        assert len(_rules(page)) == 3
        ratios = page.evaluate(CELL_RATIO)
        assert len(ratios) == 8 and min(ratios) >= 4.5, ratios
        page.keyboard.press("Control+s")
        page.wait_for_function("window.__log.publish.length > 0")
        saved = json.loads(published(page, "sheet.json"))
        assert errors == []
    assert [rule["type"] for rule in saved["sheets"][0]["cf"]] == ["between", "scale", "bar"]
    openpyxl = pytest.importorskip("openpyxl")
    result = spreadsheet.EXPORTS["xlsx"].run({"sheet.json": json.dumps(saved).encode()}, "Scores")
    sheet = openpyxl.load_workbook(io.BytesIO(result.content))["Scores"]
    found = {str(item.sqref): [rule.type for rule in item.rules] for item in sheet.conditional_formatting}
    assert found == {"B2:B7": ["cellIs", "dataBar"], "C2:C7": ["colorScale"]}
    between = next(rule for item in sheet.conditional_formatting for rule in item.rules if rule.type == "cellIs")
    assert between.operator == "between" and between.formula == ["50", "70"] and between.dxf.font.b


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_every_fill_reads_in_both_themes(tmp_path, scheme):
    book = json.loads(json.dumps(SCORES))
    book["sheets"][0]["cf"] = [{"range": "B2:B7", "type": "scale", "colors": ["#ffffff", "#d9825b", "#1e3a8a"]},
                               {"range": "C2:C7", "type": "scale", "colors": ["#fde68a", "#e67c73"]}]
    with opened(tmp_path, "spreadsheet", {"sheet.json": json.dumps(book)}, "Scores", color_scheme=scheme) as (page, errors):
        page.wait_for_function(READY, timeout=20000)
        ratios = page.evaluate(CELL_RATIO)                             # the ink picked by contrast for each fill
        assert len(ratios) == 12 and min(ratios) >= 4.5, ratios
        page.locator('[data-act="cf"]').click()
        page.locator(".sh-panel .cf-chip").first.wait_for()
        chips = page.evaluate(CELL_RATIO.replace(".rg.main-c .c[style*=\"background\"]", ".sh-panel .cf-style:not([hidden]) .cf-chip"))
        assert len(chips) >= 6 and min(chips) >= 7, chips                # the style presets: 7:1 and more
        assert errors == []
