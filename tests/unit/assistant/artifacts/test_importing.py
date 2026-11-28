"""Office files made into artifacts (importing.py): the kind from the extension, xlsx / csv / docx / pptx read by Python,
ods / odt / odp through LibreOffice first (where soffice is installed), a dashboard from a sheet, the refusals."""

from __future__ import annotations

import io
import json

import pytest

from engine.assistant.artifacts import kinds
from engine.assistant.artifacts.importing import MAX_IMPORT_BYTES, ImportRefused, dashboard_files, import_file
from engine.assistant.artifacts.kinds import sheet_model
from engine.assistant.artifacts.kinds.office import convert, missing_office

needs_office = pytest.mark.skipif(missing_office() is not None, reason="LibreOffice is not installed")


def _xlsx() -> bytes:
    openpyxl = pytest.importorskip("openpyxl")
    workbook = openpyxl.Workbook()
    sheet = workbook.active
    sheet.title = "Sales"
    for row in (("Month", "Revenue"), ("Jan", 120), ("Feb", 150)):
        sheet.append(row)
    sheet["C2"] = "=B2*2"
    out = io.BytesIO()
    workbook.save(out)
    return out.getvalue()


def _docx() -> bytes:
    docx = pytest.importorskip("docx")
    document = docx.Document()
    document.add_heading("Minutes", level=1)
    document.add_paragraph("Agreed on **nothing**.")
    out = io.BytesIO()
    document.save(out)
    return out.getvalue()


def test_xlsx_becomes_a_spreadsheet():
    made = import_file("Q1 sales.xlsx", _xlsx())
    book = json.loads(made.files["sheet.json"])
    assert made.kind == "spreadsheet" and made.title == "Q1 sales"
    assert book["sheets"][0]["name"] == "Sales" and book["sheets"][0]["cells"]["C2"] == {"f": "=B2*2"}
    assert kinds.KINDS["spreadsheet"].validate(made.files) == []


def test_csv_and_tsv():
    made = import_file("people.csv", "name;age\nAda;36\n".encode("cp1252"))
    assert json.loads(made.files["sheet.json"])["sheets"][0]["cells"]["B2"] == {"v": 36}
    tsv = import_file("t.tsv", b"a\tb\n1\t2\n")
    assert json.loads(tsv.files["sheet.json"])["sheets"][0]["cells"]["B2"] == {"v": 2}


def test_a_sheet_as_a_dashboard():
    made = import_file("sales.xlsx", _xlsx(), kind="dashboard")
    spec = json.loads(made.files["dashboard.json"])
    assert made.kind == "dashboard" and made.files["data.csv"].startswith("Month,Revenue")
    assert spec["charts"][0] == {"type": "bar", "title": "Revenue", "data": "data.csv", "x": "Month",
                                 "y": ["Revenue"], "wide": True}
    assert kinds.KINDS["dashboard"].validate(made.files) == []
    words = dashboard_files(sheet_model.from_csv("a,b\nx,y\n"), "Words")
    assert json.loads(words["dashboard.json"])["charts"][0]["type"] == "table"


def test_docx_becomes_a_document():
    made = import_file("minutes.docx", _docx())
    assert made.kind == "document" and made.files["index.md"].startswith("# Minutes\n\nAgreed on \\*\\*nothing")


def test_markdown_and_text_are_kept():
    assert import_file("notes.md", b"# Hi\n").files == {"index.md": "# Hi\n"}


def test_pptx_becomes_slides():
    pytest.importorskip("pptx")
    deck = kinds.export("slides", "pptx", {"slides.md": "# A\n\n- one\n"}, "D").content
    made = import_file("talk.pptx", deck)
    assert made.kind == "slides" and made.files["slides.md"] == "# A\n\n- one\n"


def test_refusals():
    with pytest.raises(ImportRefused, match="cannot become an artifact"):
        import_file("virus.exe", b"MZ")
    with pytest.raises(ImportRefused, match="a slides is made from"):
        import_file("data.csv", b"a\n1\n", kind="slides")
    with pytest.raises(ImportRefused, match="larger than"):
        import_file("big.csv", b"x" * (MAX_IMPORT_BYTES + 1))
    with pytest.raises(ImportRefused, match="could not be read"):
        import_file("broken.xlsx", b"not a zip")


@needs_office
def test_open_document_formats_through_libreoffice():
    pytest.importorskip("openpyxl")
    ods = convert(_xlsx(), ".xlsx", "ods")
    book = json.loads(import_file("sales.ods", ods).files["sheet.json"])
    cells = book["sheets"][0]["cells"]
    assert cells["A2"] == {"v": "Jan"} and cells["C2"]["f"] == "=B2*2" and cells["C2"]["v"] == 240
    odt = convert(_docx(), ".docx", "odt")
    assert import_file("minutes.odt", odt).files["index.md"].startswith("# Minutes")
    pytest.importorskip("pptx")
    odp = convert(kinds.export("slides", "pptx", {"slides.md": "# A\n\n- one\n"}).content, ".pptx", "odp")
    assert import_file("talk.odp", odp).files["slides.md"].startswith("# A")


def test_missing_libreoffice_is_named(monkeypatch):
    from engine.assistant.artifacts.kinds import office

    monkeypatch.setattr(office, "missing_office", lambda: "LibreOffice is not installed")
    with pytest.raises(ImportRefused, match="LibreOffice is not installed"):
        import_file("sales.ods", b"PK")
