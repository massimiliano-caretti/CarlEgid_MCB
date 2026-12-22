"""The spreadsheet kind: sheet.json checked and cleaned, the editor page, CSV sources, the formula engine (node, the
vectors of tests/fixtures/artifacts/formula_vectors.json), the cell operations, and the xlsx / csv / ods / pdf exports."""

from __future__ import annotations

import io
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from engine.assistant.artifacts import kinds
from engine.assistant.artifacts.kinds import sheet_model as model
from engine.assistant.artifacts.kinds.base import ASSETS
from engine.assistant.artifacts.kinds.office import missing_office
from engine.assistant.artifacts.kinds.sheet_xlsx import book_to_xlsx, xlsx_to_book
from engine.assistant.artifacts.kinds.spreadsheet import KIND

DATA = Path(__file__).resolve().parents[5] / "tests" / "fixtures" / "artifacts"
needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
needs_office = pytest.mark.skipif(missing_office() is not None, reason="LibreOffice is not installed")

BOOK = {"sheets": [
    {"name": "Budget", "freeze": 1, "colWidths": {"A": 160},
     "cells": {"A1": {"v": "Item", "b": True}, "B1": {"v": "Cost", "b": True},
               "A2": {"v": "Rent"}, "B2": {"v": 900, "fmt": "currency"},
               "A3": {"v": "Food"}, "B3": {"v": 432.5, "fmt": "currency", "dec": 1},
               "A4": {"v": "Total"}, "B4": {"f": "=SUM(B2:B3)", "v": 1332.5, "fmt": "currency"},
               "C4": {"f": "=B4/Notes!A1", "align": "right"}}},
    {"name": "Notes", "cells": {"A1": {"v": 2}}}], "active": 0}
SOURCE = {"sheet.json": json.dumps(BOOK)}


def test_validate_and_clean():
    assert KIND.validate(SOURCE) == []
    assert "sheet.csv" in KIND.validate({})[0]
    assert KIND.validate({"sheet.json": "{"}) == ["sheet.json line 1 column 2: Expecting property name enclosed in "
                                                  "double quotes"]
    assert KIND.validate({"sheet.json": '{"sheets": []}'}) == []                      # an empty book: one sheet
    bad = {"sheets": [{"name": "S", "cells": {"A0": {"v": 1}, "ZZZ1": {"v": 2}, "B2": {"f": 3}, "C3": {"v": 4}}}]}
    files = kinds.render("spreadsheet", {"sheet.json": json.dumps(bad)})
    assert json.loads(files["sheet.json"])["sheets"][0]["cells"] == {"C3": {"v": 4}}   # repaired, not refused
    cleaned = model.load_value({"sheets": [{"name": "a/b:c", "cells": {"a1": 5, "B2": {"f": "SUM(A1)", "fmt": "odd",
                                                                                   "dec": 99, "b": "yes"}}},
                                           {"name": "A/B:C"}], "active": 7})
    assert cleaned["sheets"][0]["name"] == "abc" and cleaned["sheets"][1]["name"] == "ABC (2)"
    assert cleaned["sheets"][0]["cells"] == {"A1": {"v": 5}, "B2": {"f": "=SUM(A1)"}} and cleaned["active"] == 0


def test_page_is_the_editor_with_a_static_table(parse_html):
    files = kinds.render("spreadsheet", SOURCE, "Budget 2026")
    parsed = parse_html(files["index.html"])
    html = files["index.html"].decode()
    assert "<title>Budget 2026</title>" in html and "<td>1332.5</td>" in html     # readable without script
    # the page carries its own data only: the code, the labels and the style sheet are shared files of the version
    shared = sorted((path for path in files if path.startswith("_vendor/carlegid-spreadsheet.")),
                    key=lambda path: path.rsplit(".", 1)[1])
    assert [path.rsplit(".", 1)[1] for path in shared] == ["css", "js"] and len(html) < 40_000
    assert [found.get("src") for name, found in parsed.tags if name == "script" and found.get("src")] == [shared[1]]
    assert [found.get("href") for name, found in parsed.tags if name == "link"] == [shared[0]]
    standalone = parse_html(kinds.export("spreadsheet", "html", SOURCE, "Budget 2026").content)
    assert standalone.self_contained()
    code = [script for script in standalone.scripts if not script.startswith("{")]
    assert len(code) == 2 and "CarlEgidFormula" in code[0] and "CarlEgidSheetView" in code[0]
    assert "CarlEgidSheetLate" in code[1] and "CarlEgidDemandTexts" in code[1]      # the editing tools, inline too
    assert '"SOMMA":"SUM"' in code[0] and "CarlEgidSheetChart" in code[0] and "carlegid-texts" in code[0]
    assert files["sheet.json"] == SOURCE["sheet.json"].encode()
    assert "eval(" not in code[0] and "new Function" not in code[0]


def test_a_csv_source_becomes_a_sheet():
    files = kinds.render("spreadsheet", {"data.csv": "Name;Score\nAda;9\nBob;7.5\n=1+1;x\n"})
    book = json.loads(files["sheet.json"])
    cells = book["sheets"][0]["cells"]
    assert book["sheets"][0]["name"] == "data" and book["sheets"][0]["freeze"] == 1 and cells["A1"]["b"] is True
    assert cells["B2"] == {"v": 9} and cells["B3"] == {"v": 7.5} and cells["A4"] == {"f": "=1+1"}


def test_typed_values():
    assert model.typed("12") == {"v": 12} and model.typed("-1.5e2") == {"v": -150.0}
    assert model.typed("TRUE") == {"v": True} and model.typed("12%") == {"v": 0.12, "fmt": "percent"}
    assert model.typed("  ") is None and model.typed("hello") == {"v": "hello"}


@needs_node
def test_formula_engine_vectors():
    done = subprocess.run(["node", str(DATA / "formula_runner.mjs"), str(ASSETS), str(DATA / "formula_vectors.json")],
                          capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    result = json.loads(done.stdout)
    assert result["failures"] == [] and result["passed"] >= 480
    assert result["missing"] == [] and result["functions"] >= 190                  # every alias names a function


OPS_SCRIPT = r"""
const vm = require("node:vm"), fs = require("node:fs"), path = require("node:path");
const context = vm.createContext({});
for (const name of ["formula.js", "formula_graph.js", "formula_functions.js", "formula_dates.js", "sheet_format.js", "sheet_ops.js"])
  vm.runInContext(fs.readFileSync(path.join(process.argv[1], name), "utf8"), context);
const O = context.CarlEgidSheetOps, F = context.CarlEgidFormula;
const out = {};
out.shift = O.shiftFormula('=A1+$B$2+Sheet2!C3+SUM(A1:B2)&"A1"', 2, 1);
const book = {sheets: [{name: "S", cells: {A1: {v: 1}, A2: {v: 2}, A3: {v: 3}, B1: {f: "=SUM(A1:A3)"}, B2: {f: "=A2*2"}, C1: {f: "=A2+1"}}},
                       {name: "T", cells: {A1: {f: "=S!A3"}}}]};
O.insertDelete(book, 0, "row", 1, 1);
out.inserted = [book.sheets[0].cells.A4, book.sheets[0].cells.B1.f, book.sheets[0].cells.B3.f, book.sheets[1].cells.A1.f];
O.insertDelete(book, 0, "row", 1, -1);
out.back = [book.sheets[0].cells.B1.f, book.sheets[0].cells.B2.f, book.sheets[0].cells.C1.f];
O.insertDelete(book, 0, "row", 1, -1);
out.deleted = [book.sheets[0].cells.B1.f, book.sheets[0].cells.C1.f, book.sheets[0].cells.B2];
O.insertDelete(book, 0, "col", 0, 1);
out.column = [book.sheets[0].cells.C1.f, book.sheets[0].cells.D1.f, book.sheets[1].cells.A1.f];
const fill = {name: "F", cells: {A1: {v: 2}, A2: {v: 4}, B1: {f: "=A1*10"}}};
O.autofill(fill, 0, 0, 1, 0, 4);
O.autofill(fill, 0, 1, 0, 1, 2);
out.fill = [fill.cells.A3.v, fill.cells.A5.v, fill.cells.B2.f, fill.cells.B3.f];
const sorted = {name: "S", freeze: 1, cells: {A1: {v: "n"}, A2: {v: 3}, A3: {v: 1}, A4: {v: 2}, B2: {v: "c"}, B3: {v: "a"}}};
const wb = new F.Workbook({sheets: [sorted]}).recalc();
O.sortRows(sorted, wb, 0, 0, 1, false);
out.sorted = [sorted.cells.A1.v, sorted.cells.A2.v, sorted.cells.A3.v, sorted.cells.A4.v, sorted.cells.B2.v];
const party = {name: "P", cells: {A1: {v: "Item", b: true}, B1: {v: "Qty", b: true}, C1: {v: "Price", b: true}, D1: {v: "Total", b: true},
  A2: {v: "Pizza"}, B2: {v: 6}, C2: {v: 8.5}, D2: {f: "=B2*C2"}, A3: {v: "Drinks"}, B3: {v: 12}, C3: {v: 1.8}, D3: {f: "=B3*C3"},
  A4: {v: "Cake"}, B4: {v: 1}, C4: {v: 24}, D4: {f: "=B4*C4+$F$1"}, A5: {v: "Total"}, D5: {f: "=SUM(D2:D4)"}, F1: {v: 0}}};
const pb = new F.Workbook({sheets: [party]}).recalc(), table = O.region(party, 2, 1);
const head = O.hasHeader(party, pb, 0, table), last = O.dataEnd(party, table, table.r1 + 1);
O.sortRange(party, pb, 0, {r1: 1, c1: table.c1, r2: last, c2: table.c2}, [{col: 3, desc: true}]);
pb.load({sheets: [party]}); pb.recalc();
out.party = [table, head, last, [1, 2, 3, 4].map((r) => [pb.cellValue(0, r, 0), pb.cellValue(0, r, 3)]), party.cells.D2.f, party.cells.D3.f, party.cells.D4.f, party.cells.D5.f];
const two = {name: "K", cells: {A1: {v: "b"}, B1: {v: 2}, A2: {v: "a"}, B2: {v: 9}, A3: {v: "b"}, B3: {v: 1}, A4: {v: "a"}, B4: {v: 3}}};
const kb = new F.Workbook({sheets: [two]}).recalc();
O.sortRange(two, kb, 0, {r1: 0, c1: 0, r2: 3, c2: 1}, [{col: 0, desc: false}, {col: 1, desc: true}]);
out.twoKeys = [0, 1, 2, 3].map((r) => two.cells["A" + (r + 1)].v + two.cells["B" + (r + 1)].v);
out.lines = [O.shiftFormula('=SUM(A:A)+SUM($B:C)+SUM(2:3)+S!A:B+"A:A"', 2, 1), O.shiftFormula("=SUM(A:A)+SUM(2:3)", -5, 0)];
const lines = {sheets: [{name: "S", cells: {E9: {f: "=SUM(A:C)+SUM(2:4)+SUM(B:B)"}}}]};
O.insertDelete(lines, 0, "row", 0, -1);
O.insertDelete(lines, 0, "col", 1, -1);
out.lines.push(lines.sheets[0].cells.D8.f);
out.typed = [["12 €", "it-IT"], ["$5", "en-US"], ["-$5.25", "en-US"], ["1.234,50", "it-IT"], ["1,234.50", "en-US"],
             ["1,5", "it-IT"], ["1,5", "en-US"], ["1.234", "it-IT"]].map(([text, locale]) => {
  const cell = O.parseInput(text, null, locale);
  return [cell, O.display(cell.v, cell, locale)];
});
out.dated = [O.parseInput("=TODAY()"), O.display(46372, {f: "=TODAY()+1"}, "en-US"), O.display(3, {f: "=A1+2"}, "en-US")];
out.tsv = O.fromTsv(O.toTsv([["a", "b\tc"], ["\"q\"", ""]]));
out.display = [O.display(0.256, {fmt: "percent", dec: 1}, "en-US"), O.display(45000, {fmt: "date"}, "it-IT"),
               O.display({error: "#N/A"}), O.display(1/3), O.display(45000, {fmt: "date"}, "en-US"),
               O.display(45000.75, {fmt: "time"}, "it-IT"), O.display(1234.5, {fmt: "currency"}, "de-DE")];
out.input = [O.parseInput("15/03/2023", null, "it-IT"), O.parseInput("=A1"), O.parseInput("50%"), O.parseInput("x", {b: true}),
             O.parseInput("3/15/2023", null, "en-US"), O.parseInput("2023-03-15"), O.parseInput("18:00")];
console.log(JSON.stringify(out));
"""


@needs_node
def test_cell_operations():
    english = {**os.environ, "LANG": "en_US.UTF-8", "LC_ALL": "en_US.UTF-8"}          # the number formats' locale
    done = subprocess.run(["node", "-e", OPS_SCRIPT, str(ASSETS)], capture_output=True, text=True, timeout=60,
                          env=english)
    assert done.returncode == 0, done.stderr
    out = json.loads(done.stdout)
    assert out["shift"] == '=B3+$B$2+Sheet2!D5+SUM(B3:C4)&"A1"'
    assert out["inserted"] == [{"v": 3}, "=SUM(A1:A4)", "=A3*2", "=S!A4"]
    assert out["back"] == ["=SUM(A1:A3)", "=A2*2", "=A2+1"]
    assert out["deleted"] == ["=SUM(A1:A2)", "=#REF!+1", None]
    assert out["column"] == ["=SUM(B1:B2)", "=#REF!+1", "=S!B2"]
    assert out["fill"] == [6, 10, "=A2*10", "=A3*10"]
    assert out["sorted"] == ["n", 1, 2, 3, "a"]
    assert out["party"] == [{"r1": 0, "c1": 0, "r2": 4, "c2": 3}, True, 3,     # the totals row stays below the data
                            [["Pizza", 51], ["Cake", 24], ["Drinks", 21.6], ["Total", 96.6]],
                            "=B2*C2", "=B3*C3+$F$1", "=B4*C4", "=SUM(D2:D4)"]     # each formula follows its row
    assert out["twoKeys"] == ["a9", "a3", "b2", "b1"]
    assert out["lines"] == ['=SUM(B:B)+SUM($B:D)+SUM(4:5)+S!B:C+"A:A"', "=SUM(A:A)+SUM(#REF!)",
                            "=SUM(A:B)+SUM(1:3)+SUM(#REF!)"]                  # a deleted whole column: #REF!
    assert out["typed"] == [[{"v": 12, "fmt": "currency", "cur": "EUR"}, "12,00\u00a0€"],
                            [{"v": 5, "fmt": "currency", "cur": "USD"}, "$5.00"],
                            [{"v": -5.25, "fmt": "currency", "cur": "USD"}, "-$5.25"],
                            [{"v": 1234.5, "fmt": "number", "dec": 2}, "1234,50"],
                            [{"v": 1234.5, "fmt": "number", "dec": 2}, "1,234.50"],
                            [{"v": 1.5, "fmt": "number", "dec": 1}, "1,5"], [{"v": "1,5"}, "1,5"],
                            [{"v": 1234, "fmt": "number", "dec": 0}, "1234"]]   # Italian "1.234": the dot groups thousands
    assert out["dated"] == [{"f": "=TODAY()", "fmt": "date"}, "12/16/2026", "3"]
    assert out["tsv"] == [["a", "b\tc"], ['"q"', ""]]
    assert out["display"] == ["25.6%", "15/03/2023", "#N/A", "0.333333333333", "03/15/2023", "18:00", "1.234,50 €"]
    assert out["input"] == [{"v": 45000, "fmt": "date"}, {"f": "=A1"}, {"v": 0.5, "fmt": "percent"},
                            {"b": True, "v": "x"}, {"v": 45000, "fmt": "date"}, {"v": 45000, "fmt": "date"},
                            {"v": 0.75, "fmt": "time"}]


def test_xlsx_round_trip():
    pytest.importorskip("openpyxl")
    from openpyxl import load_workbook

    result = kinds.export("spreadsheet", "xlsx", SOURCE, "Budget")
    assert result.ok and result.filename == "Budget.xlsx" and result.content[:2] == b"PK"
    workbook = load_workbook(io.BytesIO(result.content))
    sheet = workbook["Budget"]
    assert sheet["B4"].value == "=SUM(B2:B3)" and sheet["B2"].number_format.endswith("€")
    assert sheet["A1"].font.b and sheet.freeze_panes == "A2" and workbook.sheetnames == ["Budget", "Notes"]
    back = xlsx_to_book(result.content)
    cells = back["sheets"][0]["cells"]
    assert cells["B4"]["f"] == "=SUM(B2:B3)" and cells["B2"]["v"] == 900 and cells["B2"]["fmt"] == "currency"
    assert cells["B3"]["dec"] == 1 and cells["A1"]["b"] is True and cells["C4"]["align"] == "right"
    assert back["sheets"][0]["colWidths"]["A"] == 160 and back["sheets"][0]["freeze"] == 1


def test_xlsx_import_keeps_cached_values_and_dates():
    pytest.importorskip("openpyxl")
    import datetime as dt

    from openpyxl import Workbook

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Dates"
    sheet["A1"], sheet["A2"], sheet["B1"] = dt.date(2023, 3, 15), 0.25, "=A2*2"
    sheet["A2"].number_format = "0.0%"
    out = io.BytesIO()
    workbook.save(out)
    cells = xlsx_to_book(out.getvalue())["sheets"][0]["cells"]
    assert cells["A1"] == {"v": 45000, "fmt": "date"} and cells["A2"] == {"v": 0.25, "fmt": "percent", "dec": 1}
    assert cells["B1"] == {"f": "=A2*2"}                                  # openpyxl kept no computed value


def test_csv_and_json_exports():
    csv_text = kinds.export("spreadsheet", "csv", SOURCE).content.decode()
    assert csv_text.splitlines() == ["Item,Cost,", "Rent,900,", "Food,432.5,", "Total,1332.5,=B4/Notes!A1"]
    assert json.loads(kinds.export("spreadsheet", "json", SOURCE).content)["sheets"][1]["name"] == "Notes"


def test_blank_is_a_valid_empty_sheet():
    blank = KIND.blank("Anything")
    assert KIND.validate(blank) == [] and json.loads(blank["sheet.json"])["sheets"][0]["cells"] == {}


@needs_office
def test_ods_and_pdf_through_libreoffice():
    pytest.importorskip("openpyxl")
    ods = kinds.export("spreadsheet", "ods", SOURCE, "Budget")
    assert ods.ok, ods.message
    assert ods.filename == "Budget.ods" and ods.content[:2] == b"PK" and b"opendocument.spreadsheet" in ods.content[:200]
    pdf = kinds.export("spreadsheet", "pdf", SOURCE, "Budget")
    assert pdf.ok and pdf.content.startswith(b"%PDF")


def test_office_exports_say_what_is_missing(monkeypatch):
    from engine.assistant.artifacts.kinds import office

    monkeypatch.setattr(office, "missing_office", lambda: "LibreOffice is not installed")
    result = kinds.export("spreadsheet", "ods", SOURCE)
    assert not result.ok and result.message == "LibreOffice is not installed"


# ----- what a small local model writes ----------------------------------------------------------------------------

def _sheet(files) -> dict:
    return json.loads(files["sheet.json"])["sheets"]


def test_fenced_csv_with_italian_numbers_and_formulas():
    text = ("```csv\nVoce ; Importo ; IVA\nAffitto ; 1.200,50 ; 22%\nSpesa;€ 85,30;10 %\n"
            "Totale;=SOMMA(B2:B3);=SUM(B2:B3)*C2\n```\n")
    files, removed = kinds.render_parts("spreadsheet", {"sheet.csv": text})
    cells = _sheet(files)[0]["cells"]
    assert removed == ["sheet.csv"] and "sheet.csv" not in files
    assert cells["A1"] == {"v": "Voce", "b": True} and cells["B2"] == {"v": 1200.5}
    assert cells["C2"] == {"v": 0.22, "fmt": "percent"} and cells["B3"] == {"v": 85.3, "fmt": "currency"}
    assert cells["B4"] == {"f": "=SOMMA(B2:B3)"} and cells["C4"] == {"f": "=SUM(B2:B3)*C2"}
    assert _sheet(files)[0]["freeze"] == 1


def test_csv_written_as_the_entry_and_comma_formulas():
    text = 'Name,Score,Grade\nAda,9.5,"=IF(B2>6,""pass"",""fail"")"\nBob,5,=IF(B3>6,"pass","fail")\n'
    cells = _sheet(kinds.render("spreadsheet", {"sheet.json": text}))[0]["cells"]
    assert cells["C2"] == {"f": '=IF(B2>6,"pass","fail")'} and cells["C3"] == {"f": '=IF(B3>6,"pass","fail")'}
    assert cells["B2"] == {"v": 9.5}


def test_markdown_table_and_several_sheets():
    table = "| Mese | Entrate |\n|---|---:|\n| Gennaio | 4.200 |\n| Febbraio | 3900,5 |\n"
    files, removed = kinds.render_parts("spreadsheet", {"sheets/Entrate.md": table,
                                                        "sheets/Uscite.csv": "Mese;Uscite\nGennaio;3100\n"})
    sheets = _sheet(files)
    assert [sheet["name"] for sheet in sheets] == ["Entrate", "Uscite"] and sorted(removed) == [
        "sheets/Entrate.md", "sheets/Uscite.csv"]
    assert sheets[0]["cells"]["B2"] == {"v": 4200} and sheets[0]["cells"]["B3"] == {"v": 3900.5}


def test_sloppy_json_is_repaired():
    text = """```json
{"sheets": [{"name": "Q1", "cells": {"A1": {"v": "x"}, "B1": {"f": "=1+1"},}},], // the first quarter
}
```"""
    assert _sheet(kinds.render("spreadsheet", {"sheet.json": text}))[0]["cells"] == {"A1": {"v": "x"},
                                                                                    "B1": {"f": "=1+1"}}
    rows = [["Item", "Cost"], ["Rent", 900], ["Food", "=B2/2"]]
    assert _sheet(kinds.render("spreadsheet", {"sheet.json": json.dumps(rows)}))[0]["cells"]["B3"] == {"f": "=B2/2"}
    records = [{"item": "Rent", "cost": 900}, {"item": "Food", "cost": 120.5}]
    assert _sheet(kinds.render("spreadsheet", {"sheet.json": json.dumps({"rows": records})}))[0]["cells"]["B3"] == {
        "v": 120.5}
    assert KIND.validate({"sheet.json": '{"title": 3}'})[0].startswith("sheet.json: write")


def test_a_later_csv_replaces_the_book(tmp_path):
    from engine.assistant.artifacts.store import ArtifactStore
    from engine.storage.database import Database

    store = ArtifactStore(Database(tmp_path / "db.sqlite"), tmp_path / "artifacts")
    from engine.assistant.artifacts.store import file_changes

    made = store.create(None, "Budget", file_changes([{"path": "sheet.csv", "content": "a;b\n1;2\n"}]), "spreadsheet")
    manifest = store.manifest(made["id"], 1)
    assert "sheet.csv" not in manifest and "sheet.json" in manifest
    store.publish(made["id"], file_changes([{"path": "sheet.csv", "content": "a;b\n7;8\n"}]))
    data, _ = store.read_file(made["id"], 2, "sheet.json")
    assert json.loads(data)["sheets"][0]["cells"]["A2"] == {"v": 7}
