"""The spreadsheet page driven with real clicks and keys: sorting (the table around a cell, its header and totals rows
kept, formulas re-based, the sort dialog with a second key)."""

from __future__ import annotations

import json

from tests.unit.assistant.artifacts.kinds.page_driver import opened

PARTY = {"sheets": [{"name": "Party", "freeze": 1, "cells": {
    "A1": {"v": "Item", "b": True}, "B1": {"v": "Quantity", "b": True}, "C1": {"v": "Unit price", "b": True},
    "D1": {"v": "Total", "b": True},
    "A2": {"v": "Pizza"}, "B2": {"v": 6}, "C2": {"v": 8.5}, "D2": {"f": "=B2*C2"},
    "A3": {"v": "Drinks"}, "B3": {"v": 12}, "C3": {"v": 1.8}, "D3": {"f": "=B3*C3"},
    "A4": {"v": "Cake"}, "B4": {"v": 1}, "C4": {"v": 24}, "D4": {"f": "=B4*C4"},
    "A5": {"v": "Decorations"}, "B5": {"v": 1}, "C5": {"v": 15}, "D5": {"f": "=B5*C5"},
    "A6": {"v": "Total"}, "D6": {"f": "=SUM(D2:D5)"}, "A7": {"v": "Per guest (10)"}, "D7": {"f": "=ROUND(D6/10,2)"}}}],
    "active": 0}
READY = "window.CarlEgidSheet && document.querySelector('.grid-wrap .c')"
GRID = """() => { const b = CarlEgidSheet.book(), out = [];
  for (let r = 0; r < 7; r++) { const v = [0, 3].map((c) => b.cellValue(0, r, c)); out.push(v.map((x) => x && x.error ? x.error : x)); }
  return out; }"""


def _goto(page, ref):
    page.locator(".name-box").click()
    page.locator(".name-box").fill(ref)
    page.keyboard.press("Enter")


def test_sorting_the_table_around_a_cell_keeps_header_totals_and_formulas(tmp_path):
    with opened(tmp_path, "spreadsheet", {"sheet.json": json.dumps(PARTY)}, "Party") as (page, errors):
        page.wait_for_function(READY, timeout=20000)
        _goto(page, "D3")
        page.locator('[data-act="sort-desc"]').click()
        assert page.evaluate(GRID) == [["Item", "Total"], ["Pizza", 51], ["Cake", 24], ["Drinks", 21.6],
                                       ["Decorations", 15], ["Total", 111.6], ["Per guest (10)", 11.16]]
        assert "A2:D5" in page.locator(".office-status").inner_text()
        _goto(page, "A2:D6")                                     # an explicit range: its totals row still stays
        page.locator('[data-act="sort-asc"]').click()
        assert page.evaluate(GRID)[1:6] == [["Cake", 24], ["Decorations", 15], ["Drinks", 21.6], ["Pizza", 51],
                                            ["Total", 111.6]]
        page.keyboard.press("Control+z")
        assert page.evaluate(GRID)[1][0] == "Pizza"

        _goto(page, "B4")                                        # the dialog: quantity Z to A, then item A to Z
        page.locator('[data-act="sort-range"]').click()
        panel = page.locator(".sh-panel")
        assert panel.locator("input[type=checkbox]").is_checked()
        panel.locator("select").nth(0).select_option(label="Quantity")
        panel.locator("select").nth(1).select_option("desc")
        panel.locator("select").nth(2).select_option(label="Item")
        panel.locator("button.primary").click()
        assert [row[0] for row in page.evaluate(GRID)[1:5]] == ["Drinks", "Pizza", "Cake", "Decorations"]
        formulas = page.evaluate("['D2','D3','D4','D5','D6'].map((n) => CarlEgidSheet.sheet().cells[n].f)")
        assert formulas == ["=B2*C2", "=B3*C3", "=B4*C4", "=B5*C5", "=SUM(D2:D5)"]
        assert errors == []


def test_typed_whole_columns_currency_and_dates(tmp_path):
    blank = {"sheets": [{"name": "S", "cells": {}}], "active": 0}
    with opened(tmp_path, "spreadsheet", {"sheet.json": json.dumps(blank)}, "Typed", locale="it-IT") as (page, errors):
        page.wait_for_function("window.CarlEgidSheet", timeout=20000)
        page.locator(".grid-wrap").click(position={"x": 80, "y": 40})
        page.keyboard.press("Control+Home")
        for text in ("12 €", "1.234,50", "$5", "=SUM(A:A)", "=SUM(1:1)", "=TODAY()"):
            page.keyboard.type(text)
            page.keyboard.press("Enter")
        shown = page.evaluate("""() => [0, 1, 2, 3, 4, 5].map((r) => { const s = CarlEgidSheet.sheet(), n = 'A' + (r + 1);
          return CarlEgidSheetOps.display(CarlEgidSheet.book().cellValue(0, r, 0), s.cells[n]); })""")
        assert shown[:3] == ["12,00 €", "1234,50", "5,00 USD"]
        assert shown[3] == "#CIRC!" and shown[4] == "12"            # A4 reads its own column; A5 sums row 1
        assert shown[5].count("/") == 2                                      # a date, not the serial number
        page.locator(".grid-wrap .c span", has_text="12,00").first.wait_for()
        assert errors == []


def test_navigation_keys_fill_and_the_cell_menu(tmp_path):
    with opened(tmp_path, "spreadsheet", {"sheet.json": json.dumps(PARTY)}, "Party") as (page, errors):
        page.wait_for_function(READY, timeout=20000)
        _goto(page, "A1")
        where = []
        for key in ("Control+ArrowDown", "Control+ArrowRight", "Control+ArrowUp", "Control+Shift+ArrowLeft", "Control+End",
                    "Control+Home", "Shift+Space"):
            page.keyboard.press(key)
            where.append(page.locator(".name-box").input_value())
        assert where[:6] == ["A7", "D7", "D1", "A1:D1", "D7", "A1"] and where[6].startswith("A1:") and where[6].endswith("1")
        _goto(page, "B2")
        page.keyboard.press("Control+Space")
        assert page.locator(".name-box").input_value().startswith("B1:B")
        _goto(page, "D2:D5")
        page.keyboard.type("x")                                           # typing still edits the cell
        page.keyboard.press("Escape")
        page.evaluate("CarlEgidSheet.setCell(1, 4, {f: '=D2*2'})")      # E2
        _goto(page, "E2:E4")
        page.keyboard.press("Control+d")
        assert page.evaluate("['E3','E4'].map((n) => CarlEgidSheet.sheet().cells[n].f)") == ["=D3*2", "=D4*2"]
        _goto(page, "E2:G2")
        page.keyboard.press("Control+r")
        assert page.evaluate("CarlEgidSheet.sheet().cells.G2.f") == "=F2*2"

        _goto(page, "A3")                                                 # the menu: right click keeps the selection
        box = page.locator(".grid-wrap").bounding_box()
        page.mouse.click(box["x"] + 300, box["y"] + 200, button="right")
        menu = page.locator(".sh-menu")
        assert menu.is_visible() and menu.locator("[role=menuitem]").count() == 10
        page.keyboard.press("Escape")
        assert menu.is_hidden()
        _goto(page, "A3")
        page.keyboard.press("Shift+F10")
        assert page.evaluate("document.activeElement.textContent") == "Cut"
        page.keyboard.press("ArrowDown")
        page.keyboard.press("Enter")                                      # Copy
        _goto(page, "A9")
        page.keyboard.press("Shift+F10")
        menu.get_by_role("menuitem", name="Paste").click()
        page.wait_for_function("CarlEgidSheet.sheet().cells.A9 && CarlEgidSheet.sheet().cells.A9.v === 'Drinks'", timeout=5000)
        page.keyboard.press("Shift+F10")
        menu.get_by_role("menuitem", name="Insert row").click()
        assert page.evaluate("CarlEgidSheet.sheet().cells.A10.v") == "Drinks"
        assert errors == []
