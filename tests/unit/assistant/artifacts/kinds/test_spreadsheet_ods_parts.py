"""A spreadsheet's charts, conditional formats and frozen panes through LibreOffice (office.py, from the .xlsx): the
.ods keeps the charts as chart objects over the cells, the conditional formats as calcext rules and the frozen
panes (sheet_ods.py writes them: LibreOffice without a window does not), all read back by importing it; the .pdf is
one landscape page with the charts drawn (their titles' text in it)."""

from __future__ import annotations

import io
import json
import re
import zipfile

import pytest

from engine.assistant.artifacts import kinds
from engine.assistant.artifacts.importing import import_file
from engine.assistant.artifacts.kinds import office
from engine.assistant.artifacts.kinds.sheet_xlsx import missing_openpyxl

pytestmark = pytest.mark.skipif(bool(office.missing_office() or missing_openpyxl()),
                                reason="LibreOffice or openpyxl is not installed")

BOOK = {"sheets": [{"name": "Sales", "freeze": 1, "freezeCols": 1, "cells": {
    "A1": {"v": "Month"}, "B1": {"v": "North"}, "C1": {"v": "South"},
    **{f"A{r}": {"v": m} for r, m in zip(range(2, 8), ("Jan", "Feb", "Mar", "Apr", "May", "Jun"))},
    **{f"B{r}": {"v": 100 + r * 7} for r in range(2, 8)}, **{f"C{r}": {"v": 80 + r * 9} for r in range(2, 8)}},
    "cf": [{"range": "B2:B7", "type": "gt", "value": 130, "fill": "#c8f0d8"},
           {"range": "C2:C7", "type": "scale", "colors": ["#f8d7c4", "#ae5630"]}, {"range": "B2:C7", "type": "bar"}],
    "charts": [{"type": "bar", "range": "A1:C7", "title": "Quarterly columns", "at": "E2", "w": 420, "h": 260},
               {"type": "pie", "range": "A1:B7", "title": "Share of North", "at": "E16", "w": 320, "h": 240}]}],
    "active": 0}


def test_ods_keeps_charts_conditional_formats_and_frozen_panes():
    result = kinds.export("spreadsheet", "ods", {"sheet.json": json.dumps(BOOK)}, "Sales")
    assert result.ok
    files = zipfile.ZipFile(io.BytesIO(result.content))
    content = files.read("content.xml").decode("utf-8")
    assert content.count("<draw:object ") == 2                                    # the two charts, linked to cells
    assert "Sales.A1:" in content or "Sales.$A$1" in content or "Sales.B2" in content
    rules = re.findall(r"<calcext:(condition|color-scale|data-bar)\b", content)
    assert sorted(set(rules)) == ["color-scale", "condition", "data-bar"]
    settings = files.read("settings.xml").decode("utf-8")
    assert re.search(r'config:name="VerticalSplitPosition"[^>]*>1<', settings)
    assert re.search(r'config:name="HorizontalSplitPosition"[^>]*>1<', settings)
    assert files.namelist()[0] == "mimetype" and files.getinfo("mimetype").compress_type == zipfile.ZIP_STORED
    back = json.loads(import_file("Sales.ods", result.content).files["sheet.json"])["sheets"][0]   # LibreOffice reads
    assert (back["freeze"], back["freezeCols"]) == (1, 1)                                     # them back
    assert [chart["type"] for chart in back["charts"]] == ["bar", "pie"]
    assert [rule["type"] for rule in back["cf"]] == ["gt", "scale", "bar"]


def test_pdf_is_one_landscape_page_with_the_charts():
    result = kinds.export("spreadsheet", "pdf", {"sheet.json": json.dumps(BOOK)}, "Sales")
    assert result.ok and result.content.startswith(b"%PDF")
    pypdf = pytest.importorskip("pypdf")
    reader = pypdf.PdfReader(io.BytesIO(result.content))
    assert len(reader.pages) == 1
    box = reader.pages[0].mediabox
    assert box.width > box.height                                               # landscape
    text = reader.pages[0].extract_text()
    assert "Quarterly columns" in text and "Share of North" in text and "Jun" in text
