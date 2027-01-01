"""The spreadsheet's named ranges, freeze panes from the cell menu, the pivot table and the phone toolbar, driven with
real clicks and keys (sheet_names.js, sheet_pivot.js, sheet_keys.js); the .xlsx keeps the names."""

from __future__ import annotations

import io
import json

import pytest

from engine.assistant.artifacts.kinds import sheet_model, spreadsheet
from tests.unit.assistant.artifacts.kinds.page_driver import opened, published
from tests.unit.assistant.artifacts.kinds.test_sheet_editing_page import PARTY, READY

SALES = {"sheets": [{"name": "Data", "cells": {
    "A1": {"v": "Region", "b": True}, "B1": {"v": "Product", "b": True}, "C1": {"v": "Sales", "b": True},
    "A2": {"v": "North"}, "B2": {"v": "Tea"}, "C2": {"v": 10}, "A3": {"v": "South"}, "B3": {"v": "Tea"}, "C3": {"v": 4},
    "A4": {"v": "North"}, "B4": {"v": "Coffee"}, "C4": {"v": 6}, "A5": {"v": "north"}, "B5": {"v": "Tea"}, "C5": {"v": 5},
    "A6": {"v": "South"}, "B6": {"v": "Coffee"}, "C6": {"v": 7}}}], "active": 0}


def _goto(page, ref):
    page.locator(".name-box").click()
    page.locator(".name-box").fill(ref)
    page.keyboard.press("Enter")


def _value(page, name, sheet=None):
    return page.evaluate(f"""() => {{ const b = CarlEgidSheet.book(), p = CarlEgidFormula.parseCell('{name}');
        const v = b.cellValue({sheet if sheet is not None else 'CarlEgidSheet.active()'}, p.row, p.col);
        return v && v.error ? v.error : v; }}""")


def test_named_ranges_from_the_name_box_and_the_panel(tmp_path):
    with opened(tmp_path, "spreadsheet", {"sheet.json": json.dumps(PARTY)}, "Party") as (page, errors):
        page.wait_for_function(READY, timeout=20000)
        _goto(page, "B2:B5")
        _goto(page, "Qty")                                          # a new name: defined over the selection
        assert "Qty" in page.locator(".office-status").inner_text()
        _goto(page, "F1")
        page.keyboard.type("=SUM(qty)*2")
        page.keyboard.press("Enter")
        assert _value(page, "F1") == 40
        _goto(page, "A1")
        _goto(page, "QTY")                                          # a defined name: goes there
        assert page.locator(".name-box").input_value() == "B2:B5"
        page.locator('[data-act="names"]').click()
        panel = page.locator(".sh-panel")
        assert panel.locator(".nm-go").count() == 1
        panel.locator("input").first.fill("Price")
        panel.locator("input").nth(1).fill("c2:c5")
        page.keyboard.press("Enter")
        assert panel.locator(".nm-go").count() == 2
        panel.locator('[aria-label="Delete Price"]').click()
        assert panel.locator(".nm-go").count() == 1
        panel.locator('[aria-label="Close"]').click()
        _goto(page, "A2")
        page.locator('[data-act="row-insert"]').click()             # the name moves with its cells
        assert page.evaluate("CarlEgidSheet.data().names") == {"Qty": "Party!$B$3:$B$6"}
        assert _value(page, "F1") == 40
        page.keyboard.press("Control+s")
        page.wait_for_function("window.__log.publish.length > 0")
        saved = json.loads(published(page, "sheet.json"))
        assert saved["names"] == {"Qty": "Party!$B$3:$B$6"}
        for _ in range(2):                                          # the insert, then the panel's delete
            page.keyboard.press("Control+z")
        assert page.evaluate("CarlEgidSheet.data().names") == {"Qty": "Party!$B$2:$B$5", "Price": "Party!$C$2:$C$5"}
        _goto(page, "A1")
        _goto(page, "1st")                                          # not a name: said, nothing defined
        assert "Not a valid name" in page.locator(".office-status").inner_text()
        assert errors == []


def test_freeze_panes_from_the_cell_menu(tmp_path):
    with opened(tmp_path, "spreadsheet", {"sheet.json": json.dumps(PARTY)}, "Party") as (page, errors):
        page.wait_for_function(READY, timeout=20000)
        box = page.locator(".grid-wrap").bounding_box()
        page.mouse.click(box["x"] + 300, box["y"] + 200, button="right")        # the sheet has its header frozen
        page.locator(".sh-menu").get_by_role("menuitem", name="Unfreeze panes").click()
        assert page.evaluate("[CarlEgidSheet.sheet().freeze || 0, CarlEgidSheet.sheet().freezeCols || 0]") == [0, 0]
        _goto(page, "B3")
        page.keyboard.press("Shift+F10")
        page.locator(".sh-menu").get_by_role("menuitem", name="Freeze up to the selection").click()
        assert page.evaluate("[CarlEgidSheet.sheet().freeze, CarlEgidSheet.sheet().freezeCols]") == [2, 1]
        page.keyboard.press("Control+z")
        assert page.evaluate("[CarlEgidSheet.sheet().freeze || 0, CarlEgidSheet.sheet().freezeCols || 0]") == [0, 0]
        assert errors == []


def test_pivot_table_to_a_new_sheet(tmp_path):
    with opened(tmp_path, "spreadsheet", {"sheet.json": json.dumps(SALES)}, "Sales") as (page, errors):
        page.wait_for_function(READY, timeout=20000)
        _goto(page, "B3")
        page.locator('[data-act="pivot"]').click()
        panel = page.locator(".sh-panel")
        assert "A1:C6" in panel.inner_text()
        selects = panel.locator("select")
        selects.nth(0).select_option(label="Region")
        selects.nth(1).select_option(label="Product")
        selects.nth(2).select_option(label="Sales")
        selects.nth(3).select_option("sum")
        panel.get_by_role("button", name="Create").click()
        assert page.evaluate("CarlEgidSheet.sheet().name") == "Pivot"
        grid = page.evaluate("""() => { const s = CarlEgidSheet.sheet(), out = [];
            for (let r = 1; r <= 4; r++) out.push(['A','B','C','D'].map((c) => (s.cells[c + r] || {}).v ?? null)); return out; }""")
        assert grid == [["Region \\ Product", "Coffee", "Tea", "Total"], ["North", 6, 15, 21], ["South", 7, 4, 11],
                        ["Total", 13, 19, 32]]
        page.locator(".sheet-tab", has_text="Data").click()
        _goto(page, "A1")
        page.locator('[data-act="pivot"]').click()
        panel.locator("select").nth(3).select_option("average")
        panel.get_by_role("button", name="Create").click()                     # Region by Product (default), average
        assert page.evaluate("CarlEgidSheet.sheet().name") == "Pivot 2"
        page.keyboard.press("Control+z")
        assert page.evaluate("CarlEgidSheet.data().sheets.map((s) => s.name)") == ["Data", "Pivot"]
        assert errors == []


def test_phone_toolbar_keeps_one_row_and_a_more_menu(tmp_path):
    with opened(tmp_path, "spreadsheet", {"sheet.json": json.dumps(PARTY)}, "Party", width=390, height=800,
                color_scheme="dark", has_touch=True) as (page, errors):
        page.wait_for_function(READY, timeout=20000)
        assert page.locator(".office-bar").bounding_box()["height"] < 56            # was about 200 px (25%)
        save = page.locator('.office-bar [data-act="save"]').bounding_box()
        assert save["x"] + save["width"] <= 390
        assert page.locator('.office-bar > .group [data-act="cf"]').count() == 0
        page.locator('[data-act="more"]').tap()
        menu = page.locator(".sh-more")
        assert menu.is_visible()
        menu.locator('[data-act="names"]').tap()
        assert menu.is_hidden() and page.locator(".sh-panel").is_visible()
        page.set_viewport_size({"width": 1280, "height": 800})
        page.wait_for_function("document.querySelector('.office-bar > .group [data-act=\"cf\"]')")
        assert page.locator('[data-act="more"]').is_hidden()
        assert errors == []


def test_names_are_cleaned_and_kept_in_xlsx():
    book = sheet_model.load_value({"sheets": [{"name": "S", "cells": {"A1": {"v": 1}, "A2": {"f": "=SUM(Data)"}}}],
                                   "names": {"Data": "S!$A$1:$A$1", "A1": "S!$A$1", "bad name": "S!$A$1",
                                             "Loose": "$A$1", "Other": "'My sheet'!$B$2"}})
    assert book["names"] == {"Data": "S!$A$1:$A$1", "Other": "'My sheet'!$B$2"}
    assert "names" not in sheet_model.load_value({"sheets": [{"name": "S", "cells": {}}]})
    pytest.importorskip("openpyxl")
    from openpyxl import load_workbook

    from engine.assistant.artifacts.kinds.sheet_xlsx import book_to_xlsx, xlsx_to_book
    data = book_to_xlsx(book)
    workbook = load_workbook(io.BytesIO(data))
    assert workbook.defined_names["Data"].attr_text == "S!$A$1:$A$1"
    assert xlsx_to_book(data)["names"] == book["names"]
    assert spreadsheet.EXPORTS["xlsx"].run({"sheet.json": json.dumps(book)}, "t").content[:2] == b"PK"
