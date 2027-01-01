"""A spreadsheet's named ranges (book["names"], 0719) survive the .ods path both ways: the ods export (LibreOffice from
the .xlsx, office.py) writes them as table:named-expressions, and importing that .ods (LibreOffice to .xlsx, then
sheet_xlsx.py) reads them back unchanged, a quoted sheet name included; a formula using a name keeps working."""

from __future__ import annotations

import io
import json
import re
import zipfile

import pytest

from engine.assistant.artifacts import kinds
from engine.assistant.artifacts.kinds import office
from engine.assistant.artifacts.importing import import_file
from engine.assistant.artifacts.kinds.sheet_xlsx import missing_openpyxl

pytestmark = pytest.mark.skipif(bool(office.missing_office() or missing_openpyxl()),
                                reason="LibreOffice or openpyxl is not installed")

NAMES = {"Qty": "Party!$B$2:$B$3", "Costs": "'My Costs'!$A$1:$A$2", "Top": "Party!$A$1"}
BOOK = {"sheets": [{"name": "Party", "cells": {"A1": "Item", "B1": "Qty", "B2": 3, "B3": 4, "B4": "=SUM(Qty)"}},
                   {"name": "My Costs", "cells": {"A1": 10, "A2": 20, "A3": "=SUM(Costs)"}}],
        "names": NAMES}


def test_named_ranges_are_written_to_and_read_from_ods():
    result = kinds.export("spreadsheet", "ods", {"sheet.json": json.dumps(BOOK)}, "Party")
    assert result.ok
    content = zipfile.ZipFile(io.BytesIO(result.content)).read("content.xml").decode("utf-8")
    written = dict(re.findall(r'<table:named-range table:name="([^"]+)"[^>]*table:cell-range-address="([^"]+)"', content))
    assert written == {"Qty": "$Party.$B$2:.$B$3", "Costs": "$&apos;My Costs&apos;.$A$1:.$A$2", "Top": "$Party.$A$1"}
    back = json.loads(import_file("Party.ods", result.content).files["sheet.json"])
    assert back["names"] == NAMES
    party, costs = back["sheets"]
    assert party["cells"]["B4"] == {"f": "=SUM(Qty)", "v": 7}
    assert costs["name"] == "My Costs" and costs["cells"]["A3"]["v"] == 30
