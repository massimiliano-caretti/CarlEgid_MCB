"""The spreadsheet kind beyond cells: formulas translated for .xlsx (Italian names, _xlfn prefixes), the sheet's parts
(conditional formats, validation, charts, merges, notes, styles, frozen panes, hidden rows / columns, filter) cleaned
and written to / read from .xlsx, spilled arrays in the CSV, the parts moved with inserted rows, and the incremental
recalculation of a 100,000-cell book (node)."""

from __future__ import annotations

import io
import json
import shutil
import subprocess

import pytest

from engine.assistant.artifacts import kinds
from engine.assistant.artifacts.kinds import sheet_model as model
from engine.assistant.artifacts.kinds.base import ASSETS
from engine.assistant.artifacts.kinds.sheet_extras import clean_extras
from engine.assistant.artifacts.kinds.sheet_formulas import from_excel, to_excel

needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")

SHEET = {
    "name": "Vendite", "freeze": 2, "freezeCols": 1, "merges": ["A1:C1", "a1:b1", "E5"],
    "hiddenRows": [7, 0, "x"], "hiddenCols": ["f", "zzz"], "rowHeights": {"3": 40, "4": 9},
    "cells": {"A1": {"v": "Report", "b": True, "bg": "#fbe3d6", "c": "#934526", "note": " Q1 numbers ", "bd": "all"},
              "A2": {"v": "Mese", "i": True, "u": True, "wrap": True}, "B2": {"v": "Vendite"}, "C2": {"v": "Pagato"},
              "A3": {"v": "Gen"}, "B3": {"v": 120}, "C3": {"v": True}, "A4": {"v": "Feb"}, "B4": {"v": 80},
              "C4": {"v": False}, "A5": {"v": "Mar"}, "B5": {"v": 150}, "C5": {"v": True},
              "B6": {"f": "=SOMMA(B3:B5;10)", "v": 360}, "D3": {"f": "=SORT(B3:B5)", "v": 80, "sp": [3, 1],
                                                                    "sa": [[80], [120], [150]]},
              "D7": {"f": "=XLOOKUP(\"Feb\",A3:A5,B3:B5)"}, "D8": {"v": 45000, "fmt": "date"}},
    "cf": [{"range": "b3:b5", "type": ">", "value": 100, "fill": "#c8f0d8"},
           {"range": "B3:B5", "type": "between", "value": 50, "value2": 100, "color": "#c0392b"},
           {"range": "A3:A5", "type": "contiene", "text": "e"}, {"range": "B3:B5", "type": "top", "n": 1},
           {"range": "B3:B5", "type": "scale"}, {"range": "B3:B5", "type": "bar", "color": "#2a78d6"},
           {"range": "B3", "type": "odd"}, {"range": "nope", "type": "gt", "value": 1}],
    "validation": [{"range": "A3:A5", "type": "dropdown", "values": "Gen, Feb, Mar"},
                   {"range": "C3:C5", "type": "checkbox"}, {"range": "E3", "type": "list", "source": "=Liste!$A$1:$A$3"},
                   {"range": "E4", "type": "list"}],
    "charts": [{"type": "barre", "range": "A2:B5", "title": "Vendite", "at": "F2", "w": 400, "h": 260},
               {"type": "torta", "range": "A2:B5"}, {"type": "radar", "range": "A2:B5"}],
    "filter": {"range": "A2:C5", "hide": {"A": ["Feb"], "zz9": ["x"]}},
}
BOOK = {"sheets": [SHEET, {"name": "Liste", "cells": {"A1": {"v": "x"}}}]}


def test_formulas_for_excel():
    assert to_excel('=SOMMA(A1;B1)&";"') == '=SUM(A1,B1)&";"'
    assert to_excel("=se(A1>0;CERCA.VERT(A1;B:B;2;FALSO);VERO)") == "=IF(A1>0,VLOOKUP(A1,B:B,2,FALSE),TRUE)"
    assert to_excel("=SOMMA.PIU.SE(B1:B3;A1:A3;\"x\")") == '=SUMIFS(B1:B3,A1:A3,"x")'
    assert to_excel("=XLOOKUP(1,A1:A3,B1:B3)+FILTER(A1:A3,B1:B3>1)") == \
        "=_xlfn.XLOOKUP(1,A1:A3,B1:B3)+_xlfn._xlws.FILTER(A1:A3,B1:B3>1)"
    assert to_excel("=SUM({1,2;3,4})") == "=SUM({1,2;3,4})"                       # an array's ";" stays a row break
    assert from_excel("=_xlfn.XLOOKUP(1,A:A,B:B)&\"_xlfn.\"") == '=XLOOKUP(1,A:A,B:B)&"_xlfn."'


def test_sheet_parts_are_cleaned():
    clean = clean_extras(SHEET)
    assert clean["freeze"] == 2 and clean["freezeCols"] == 1
    assert clean["merges"] == ["A1:C1"] and clean["hiddenRows"] == [7] and clean["hiddenCols"] == ["F"]
    assert clean["rowHeights"] == {"3": 40}
    assert [rule["type"] for rule in clean["cf"]] == ["gt", "between", "text", "top", "scale", "bar"]
    assert clean["cf"][0]["range"] == "B3:B5" and clean["cf"][4]["colors"] == ["#f8d7c4", "#ae5630"]
    assert clean["validation"] == [{"range": "A3:A5", "type": "list", "values": ["Gen", "Feb", "Mar"]},
                                   {"range": "C3:C5", "type": "checkbox"},
                                   {"range": "E3", "type": "list", "source": "Liste!A1:A3"}]
    assert [(chart["type"], chart.get("at")) for chart in clean["charts"]] == [("bar", "F2"), ("pie", None)]
    assert clean["filter"] == {"range": "A2:C5", "hide": {"A": ["Feb"]}}
    cell = model.load_value(BOOK)["sheets"][0]["cells"]["A1"]
    assert cell == {"v": "Report", "b": True, "c": "#934526", "bg": "#fbe3d6", "bd": "trbl", "note": "Q1 numbers"}


def test_spilled_values_reach_the_csv_and_the_static_view():
    files = kinds.render("spreadsheet", {"sheet.json": json.dumps(BOOK)})
    lines = kinds.export("spreadsheet", "csv", {"sheet.json": files["sheet.json"].decode()}).content.decode().splitlines()
    assert [line.split(",")[3] for line in lines[2:5]] == ["80", "120", "150"]


def test_xlsx_export_writes_the_sheet_parts():
    pytest.importorskip("openpyxl")
    from openpyxl import load_workbook

    result = kinds.export("spreadsheet", "xlsx", {"sheet.json": json.dumps(BOOK)}, "Vendite")
    workbook = load_workbook(io.BytesIO(result.content))
    sheet = workbook["Vendite"]
    assert sheet["B6"].value == "=SUM(B3:B5,10)" and sheet["D7"].value.startswith("=_xlfn.XLOOKUP(")
    assert sheet["D3"].value.ref == "D3:D5" and sheet["D3"].value.text == "=_xlfn._xlws.SORT(B3:B5)"
    assert sheet["D8"].number_format == "mm-dd-yy"                                  # Excel's locale date
    assert sheet.freeze_panes == "B3" and [str(m) for m in sheet.merged_cells.ranges] == ["A1:C1"]
    assert sheet.row_dimensions[7].hidden and sheet.column_dimensions["F"].hidden
    assert sheet.row_dimensions[4].hidden                                          # the filter hides "Feb"
    assert sheet.auto_filter.ref == "A2:C5"
    a1 = sheet["A1"]
    assert a1.font.b and a1.font.color.rgb == "FF934526" and a1.fill.start_color.rgb == "FFFBE3D6"
    assert a1.comment.text == "Q1 numbers" and a1.border.top.style == "thin"
    assert sheet["A2"].font.i and sheet["A2"].alignment.wrap_text
    kinds_of_rules = sorted(rule.type for cf in sheet.conditional_formatting for rule in cf.rules)
    assert kinds_of_rules == ["cellIs", "cellIs", "colorScale", "dataBar", "expression", "top10"]
    lists = sorted(str(check.formula1) for check in sheet.data_validations.dataValidation)
    assert lists == ['"Gen,Feb,Mar"', '"TRUE,FALSE"', "Liste!$A$1:$A$3"]
    assert sorted(type(chart).__name__ for chart in sheet._charts) == ["BarChart", "PieChart"]


def test_xlsx_round_trip_keeps_the_sheet_parts():
    pytest.importorskip("openpyxl")
    from engine.assistant.artifacts.kinds.sheet_xlsx import book_to_xlsx, xlsx_to_book

    back = xlsx_to_book(book_to_xlsx(model.load_value(BOOK)))["sheets"][0]
    assert back["freeze"] == 2 and back["freezeCols"] == 1 and back["merges"] == ["A1:C1"]
    assert 7 in back["hiddenRows"] and back["hiddenCols"] == ["F"] and back["filter"]["range"] == "A2:C5"
    rules = {rule["type"]: rule for rule in back["cf"]}
    assert sorted(rules) == ["bar", "between", "gt", "scale", "text", "top"]
    assert rules["gt"]["value"] == 100 and rules["gt"]["fill"] == "#c8f0d8" and rules["text"]["text"] == "e"
    assert rules["between"]["value2"] == 100 and rules["top"]["n"] == 1
    assert {rule["type"] for rule in back["validation"]} == {"list", "checkbox"}
    assert any(rule.get("values") == ["Gen", "Feb", "Mar"] for rule in back["validation"])
    cells = back["cells"]
    assert cells["A1"]["note"] == "Q1 numbers" and cells["A1"]["bg"] == "#fbe3d6" and cells["A1"]["bd"] == "trbl"
    assert cells["B6"]["f"] == "=SUM(B3:B5,10)" and cells["D7"]["f"].startswith("=XLOOKUP(")
    assert cells["D8"] == {"v": 45000, "fmt": "date"}
    charts = back.get("charts", [])
    assert [chart["type"] for chart in charts] == ["bar", "pie"] and charts[0]["range"] == "A2:B5"


OPS = r"""
const vm = require("node:vm"), fs = require("node:fs"), path = require("node:path");
const context = vm.createContext({});
for (const name of ["formula.js", "formula_graph.js", "formula_functions.js", "formula_math.js", "formula_dates.js",
                    "sheet_format.js", "sheet_ops.js"])
  vm.runInContext(fs.readFileSync(path.join(process.argv[1], name), "utf8"), context);
const O = context.CarlEgidSheetOps, F = context.CarlEgidFormula, out = {};
const book = {sheets: [{name: "S", cells: {A1: {v: 1}}, merges: ["A2:B3"], cf: [{range: "A1:A9", type: "gt", value: 1}],
  charts: [{type: "bar", range: "A1:B4", at: "D5", w: 400, h: 300}], hiddenRows: [4, 8], rowHeights: {"6": 40},
  filter: {range: "A1:C9"}, validation: [{range: "B2", type: "checkbox"}]}]};
O.insertDelete(book, 0, "row", 1, 2);
const s = book.sheets[0];
out.inserted = [s.merges[0], s.cf[0].range, s.charts[0].range, s.charts[0].at, s.hiddenRows, Object.keys(s.rowHeights),
                s.filter.range, s.validation[0].range];
O.insertDelete(book, 0, "row", 3, -3);
out.deleted = [s.merges, s.cf[0].range, s.validation.length];
// incremental recalculation of 100,000 cells: 10,000 rows of 8 values, a SUM and a running total
const cells = {};
for (let r = 1; r <= 10000; r++) {
  for (let c = 0; c < 8; c++) cells[F.colName(c) + r] = {v: (r * 7 + c * 13) % 1000};
  cells["I" + r] = {f: "=SUM(A" + r + ":H" + r + ")"};
  cells["J" + r] = {f: r > 1 ? "=J" + (r - 1) + "+I" + r : "=I1"};
}
let t = performance.now();
const big = new F.Workbook({sheets: [{name: "Big", cells}]}).recalc();
out.full = performance.now() - t;
const before = big.value(0, "J10000");
cells.A9000 = {v: 1000 + cells.A9000.v};
t = performance.now();
big.update(0, [{row: 8999, col: 0}]);
out.one = performance.now() - t;
out.delta = big.value(0, "J10000") - before;
out.i9000 = big.value(0, "I9000") === cells.A9000.v + [1, 2, 3, 4, 5, 6, 7].reduce((s, c) => s + cells[F.colName(c) + 9000].v, 0);
console.log(JSON.stringify(out));
"""


@needs_node
def test_parts_follow_rows_and_the_recalculation_is_incremental():
    done = subprocess.run(["node", "-e", OPS, str(ASSETS)], capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stderr
    out = json.loads(done.stdout)
    assert out["inserted"] == ["A4:B5", "A1:A11", "A1:B6", "D7", [6, 10], ["8"], "A1:C11", "B4"]
    assert out["deleted"] == [[], "A1:A8", 0]                   # B4 was in the deleted rows
    assert out["delta"] == 1000 and out["i9000"] is True
    assert out["one"] < out["full"] / 3, out                    # only the 1,002 formulas that read A9000


def test_currency_and_date_formats_reach_the_xlsx():
    pytest.importorskip("openpyxl")
    from openpyxl import load_workbook

    book = {"sheets": [{"name": "S", "cells": {
        "A1": {"v": 5, "fmt": "currency", "cur": "USD"}, "A2": {"v": 5, "fmt": "currency"}, "A3": {"f": "=TODAY()"},
        "A4": {"f": "=ADESSO()"}, "A5": {"v": 1, "fmt": "currency", "cur": "usd"}, "A6": {"f": "=SUM(A:A)+SUM(1:2)"}}}]}
    cells = model.load(json.dumps(book))["sheets"][0]["cells"]
    assert cells["A1"]["cur"] == "USD" and "cur" not in cells["A5"]                   # an ISO code only
    sheet = load_workbook(io.BytesIO(kinds.export("spreadsheet", "xlsx", {"sheet.json": json.dumps(book)}, "t").content)).active
    assert sheet["A1"].number_format == '"$"#,##0.00' and sheet["A2"].number_format == "#,##0.00 €"
    assert sheet["A3"].number_format == "mm-dd-yy" and sheet["A4"].number_format == "m/d/yy h:mm"
    assert sheet["A6"].value == "=SUM(A:A)+SUM(1:2)"
