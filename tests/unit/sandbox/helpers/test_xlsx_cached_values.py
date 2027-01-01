"""
Cached values of the formulas in the .xlsx files CarlEgid writes (engine/sandbox/helpers/xlsx_values.py): a reader
that does not recalculate (openpyxl data_only=True, pandas, previewers) sees the numbers, not empty cells. Both
writers: the spreadsheet artifact's export (sheet_xlsx.book_to_xlsx) and the sandbox helper spreadsheet_builder.py.

Decisions checked here: a division by zero is written as Excel's error value #DIV/0! (what Excel itself shows);
a formula outside the subset keeps its formula with no cached value (unless the page computed one) and never fails
the export; Excel and LibreOffice still recalculate on open (fullCalcOnLoad).
"""

from __future__ import annotations

import io
import json
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

from engine.sandbox.helpers import xlsx_values as xv

openpyxl = pytest.importorskip("openpyxl")

HELPERS = Path(__file__).resolve().parents[4] / "engine" / "sandbox" / "helpers"


def cached(data: bytes, sheet: str | None = None) -> dict:
    book = openpyxl.load_workbook(io.BytesIO(data), data_only=True)
    target = book[sheet] if sheet else book.active
    return {cell.coordinate: cell.value for row in target.iter_rows() for cell in row if cell.value is not None}


def formulas(data: bytes, sheet: str | None = None) -> dict:
    book = openpyxl.load_workbook(io.BytesIO(data))
    target = book[sheet] if sheet else book.active
    return {cell.coordinate: cell.value for row in target.iter_rows() for cell in row
            if isinstance(cell.value, str) and cell.value.startswith("=")}


def values(cells: dict, sheets: dict | None = None) -> dict:
    found, _ = xv.evaluate({"S": cells, **(sheets or {})})
    return {address: value for (sheet, address), value in found.items() if sheet == "S"}


# --------------------------------------------------------------------------- the evaluator

def test_arithmetic_precedence_and_functions():
    got = values({"A1": 2, "A2": 3, "A3": "4", "B1": "=A1+A2*A3", "B2": "=(A1+A2)*A3", "B3": "=-A1^2",
                  "B4": "=2^3^2", "B5": "=50%*A1", "B6": "=SUM(A1:A3)", "B7": "=AVERAGE(A1:A2,10)",
                  "B8": "=MIN(A1:A2)", "B9": "=MAX(A1:A2,-1)", "C1": "=COUNT(A1:A3)", "C2": "=ROUND(2.5,0)",
                  "C3": "=ROUND(-2.345,2)", "C4": "=ROUND(1234,-2)", "C5": "=ABS(-A2)", "C6": '="n="&A1',
                  "C7": "=IF(A1>A2,\"big\",\"small\")", "C8": "=IF(A1<>2,1)", "C9": "=$A$1*Sum(A1:A2)"})
    assert got == {"B1": 14.0, "B2": 20.0, "B3": 4.0, "B4": 64.0, "B5": 1.0, "B6": 5.0, "B7": 5.0, "B8": 2.0,
                   "B9": 3.0, "C1": 2.0, "C2": 3.0, "C3": -2.35, "C4": 1200.0, "C5": 3.0, "C6": "n=2",
                   "C7": "small", "C8": False, "C9": 10.0}


def test_comparisons_and_text_follow_excel():
    got = values({"A1": "abc", "A2": 5, "B1": '=A1="ABC"', "B2": "=A2>=5", "B3": "=A1>A2", "B4": "=TRUE>A1",
                  "B5": "=A9=0", "B6": "=A9", "B7": "=A1+1", "B8": "=0.1+0.2&\"\""})
    assert got == {"B1": True, "B2": True, "B3": True, "B4": True, "B5": True, "B6": 0.0,
                   "B7": xv.Error("#VALUE!"), "B8": "0.3"}


def test_division_by_zero_is_the_excel_error_and_spreads():
    got = values({"A1": 1, "A2": 0, "B1": "=A1/A2", "B2": "=B1+1", "B3": "=SUM(B1,1)", "B4": "=AVERAGE(A5:A6)",
                  "B5": "=IF(A2=0,0,A1/A2)"})
    assert got == {"B1": xv.Error("#DIV/0!"), "B2": xv.Error("#DIV/0!"), "B3": xv.Error("#DIV/0!"),
                   "B4": xv.Error("#DIV/0!"), "B5": 0.0}


def test_unsupported_formulas_and_their_dependents_get_no_value():
    cells = {"A1": 3, "B1": "=VLOOKUP(A1,A1:A2,1)", "B2": "=B1*2", "B3": "=SUM(A:A)", "B4": "={1,2}",
             "B5": "=Nowhere!A1", "B6": "=A1*2", "B7": "=SUM(A1", "B8": "=B9+1", "B9": "=B8+1", "C1": "=C1"}
    found, skipped = xv.evaluate({"S": cells})
    assert found == {("S", "B6"): 6.0}
    assert skipped == 9


def test_the_pages_value_fills_an_unsupported_formula_and_its_dependents():
    found, skipped = xv.evaluate({"S": {"A1": 3, "B1": "=XLOOKUP(A1,A1:A2,A1:A2)", "B2": "=B1*2"}},
                                 fallback={("S", "B1"): 3})
    assert found == {("S", "B1"): 3, ("S", "B2"): 6.0} and skipped == 0


def test_cross_sheet_references_and_ranges():
    sheets = {"Data": {"A1": 10, "A2": 20, "B1": "=A1*2"},
              "My sheet": {"A1": 1},
              "S": {"A1": "=Data!A1+data!B1", "A2": "=SUM(Data!A1:B2)", "A3": "='My sheet'!A1*Data!$A$2"}}
    found, skipped = xv.evaluate(sheets)
    assert skipped == 0
    assert {address: value for (sheet, address), value in found.items() if sheet == "S"} == {
        "A1": 30.0, "A2": 50.0, "A3": 20.0}


def test_a_long_chain_needs_no_recursion():
    cells = {"A1": 1, **{f"A{row}": f"=A{row - 1}+1" for row in range(2, 5001)}, "B1": "=SUM(A1:A5000)"}
    found, skipped = xv.evaluate({"S": cells})
    assert skipped == 0 and found[("S", "A5000")] == 5000.0 and found[("S", "B1")] == 5000 * 5001 / 2


# --------------------------------------------------------------------------- the artifact export

def test_artifact_export_carries_cached_values():
    from engine.assistant.artifacts.kinds import sheet_model as model
    from engine.assistant.artifacts.kinds.sheet_xlsx import book_to_xlsx

    book = model.load_value({"sheets": [
        {"name": "Sales", "cells": {"A1": {"v": "Month"}, "B1": {"v": "Total"}, "A2": {"v": "Jan"}, "B2": {"v": 120},
                                    "A3": {"v": "Feb"}, "B3": {"v": 80.5}, "B4": {"f": "=SOMMA(B2:B3)"},
                                    "B5": {"f": "=B4/0"}, "B6": {"f": "=ROUND(MEDIA(B2:B3);1)"},
                                    "B7": {"f": "=CERCA.VERT(\"Jan\";A2:B3;2;FALSO)", "v": 120},
                                    "B8": {"f": "=TEXTJOIN(\",\";TRUE;A2:A3)"}, "B9": {"f": "=B4>100"},
                                    "C1": {"f": "=Notes!A1&\" ok\""}}},
        {"name": "Notes", "cells": {"A1": {"v": "all"}, "A2": {"f": "=Sales!B4*2"}}}]})
    data = book_to_xlsx(book)
    sales = cached(data, "Sales")
    assert sales["B4"] == 200.5 and sales["B6"] == 100.3 and sales["B9"] is True and sales["C1"] == "all ok"
    assert sales["B5"] == "#DIV/0!"
    assert sales["B7"] == 120                                    # outside the subset: the page's last value
    assert "B8" not in sales                                     # outside the subset, no page value: none
    assert cached(data, "Notes")["A2"] == 401
    written = formulas(data, "Sales")
    assert written["B4"] == "=SUM(B2:B3)" and written["B8"].startswith("=_xlfn.TEXTJOIN(")
    workbook_xml = zipfile.ZipFile(io.BytesIO(data)).read("xl/workbook.xml").decode()
    assert 'fullCalcOnLoad="1"' in workbook_xml


def test_artifact_round_trip_reads_the_cached_values_back():
    from engine.assistant.artifacts.kinds import sheet_model as model
    from engine.assistant.artifacts.kinds.sheet_xlsx import book_to_xlsx, xlsx_to_book

    book = model.load_value({"sheets": [{"name": "S", "cells": {"A1": {"v": 4}, "A2": {"f": "=A1*A1"}}}]})
    back = xlsx_to_book(book_to_xlsx(book))["sheets"][0]["cells"]
    assert back["A2"] == {"f": "=A1*A1", "v": 16}


def test_pandas_sees_numbers():
    pandas = pytest.importorskip("pandas")
    from engine.assistant.artifacts.kinds import sheet_model as model
    from engine.assistant.artifacts.kinds.sheet_xlsx import book_to_xlsx

    book = model.load_value({"sheets": [{"name": "S", "cells": {
        "A1": {"v": "x"}, "A2": {"v": 1}, "A3": {"v": 2}, "A4": {"f": "=SUM(A2:A3)"}}}]})
    frame = pandas.read_excel(io.BytesIO(book_to_xlsx(book)))
    assert frame["x"].tolist() == [1, 2, 3]


# --------------------------------------------------------------------------- the sandbox builder

def _build(tmp_path, spec: dict) -> bytes:
    path, output = tmp_path / "spec.json", tmp_path / "out.xlsx"
    path.write_text(json.dumps(spec), encoding="utf-8")
    run = subprocess.run([sys.executable, str(HELPERS / "spreadsheet_builder.py"), str(path), str(output)],
                         capture_output=True, text=True, timeout=120, cwd=tmp_path)
    assert run.returncode == 0, run.stderr
    return output.read_bytes()


def test_builder_writes_cached_values(tmp_path):
    data = _build(tmp_path, {"sheets": [
        {"name": "Q1/Q2", "rows": [["Item", "Price", "Qty"], ["a", 2.5, 4], ["b", 10, 0]],
         "formulas": {"D2": "=B2*C2", "D3": "=B3/C3", "D4": "=SUM(D2:D2)", "E1": "=NETWORKDAYS(1,2)"}},
        {"name": "Summary", "rows": [["Total"], ["='Q1-Q2'!D4+1"]]}]})
    sheet = cached(data, "Q1-Q2")
    assert sheet["D2"] == 10 and sheet["D3"] == "#DIV/0!" and sheet["D4"] == 10 and "E1" not in sheet
    assert formulas(data, "Q1-Q2")["E1"] == "=NETWORKDAYS(1,2)"
    assert cached(data, "Summary")["A2"] == 11


def test_an_evaluator_defect_never_costs_the_file(monkeypatch):
    def broken(*_args, **_kwargs):
        raise KeyError("defect")

    monkeypatch.setattr(xv, "evaluate", broken)
    workbook = openpyxl.Workbook()
    workbook.active["A1"], workbook.active["A2"] = 1, "=A1+1"
    data, filled, skipped = xv.with_cached_values(workbook)
    assert (filled, skipped) == (0, 1) and formulas(data) == {"A2": "=A1+1"} and cached(data) == {"A1": 1}


def test_fill_leaves_a_file_without_formulas_unchanged():
    workbook = openpyxl.Workbook()
    workbook.active["A1"] = 1
    data, filled, skipped = xv.with_cached_values(workbook)
    assert (filled, skipped) == (0, 0) and cached(data) == {"A1": 1}
