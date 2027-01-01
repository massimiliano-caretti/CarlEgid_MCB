"""
Review round 10, engine/formats/fiscal: hostile numbers ("1E30", "NaN", "Infinity") are reported, never an ArithmeticError
crash (FatturaPA reader and writer, LIPE / receipts XML, F24 rows), malformed F24 data is an error line, and a damaged
.zip of invoices is a problem line instead of an exception.
"""

from __future__ import annotations

import pytest

from engine.formats.fiscal import read_path
from engine.formats.fiscal.ade import check_f24, lipe_report
from engine.formats.fiscal.fatturapa import parse_invoice, root_of
from engine.formats.fiscal.fatturapa_write import InvoiceSpecError, build_invoice_xml
from tests.unit.formats.fiscal.test_fiscal_fatturapa import GOOD_BODY, invoice_xml, spec
from tests.unit.formats.fiscal.test_fiscal_ade_files import lipe


@pytest.mark.parametrize("value", ["1E30", "NaN", "Infinity", "1" * 30])
def test_hostile_invoice_numbers_are_reported_not_raised(value):
    data = invoice_xml(GOOD_BODY.replace("<ImportoTotaleDocumento>224.00", f"<ImportoTotaleDocumento>{value}"))
    invoice = parse_invoice(data, "x.xml")
    assert any("not a number" in issue.message for issue in invoice.issues)


@pytest.mark.parametrize("value", ["1e30", "99999999999999999999"])
def test_invoice_writer_refuses_huge_amounts(value):
    description = spec()
    description["lines"][0]["unit_price"] = value
    with pytest.raises(InvoiceSpecError, match="too large"):
        build_invoice_xml(description)


@pytest.mark.parametrize("value", ["NaN", "1E30", "Infinity"])
def test_lipe_hostile_amounts_are_errors(value):
    report = lipe_report(root_of(lipe(vp4=value)), "lipe.xml")
    assert any("is not an amount" in error for error in report.errors)


def test_lipe_thousands_separator_is_read():
    report = lipe_report(root_of(lipe(vp4="1.000,00")), "lipe.xml")
    assert not any("VP6" in error for error in report.errors)


def test_f24_malformed_data_is_reported():
    report = check_f24({"taxpayer_cf": "RSSMRA85T10A562S", "sections": [
        "not a section",
        {"section": "erario", "rows": ["not a row", {"code": "1001", "year": "2026", "debit": "NaN"},
                                       {"code": "1001", "year": "2026", "debit": "1.234,50"}]}]})
    text = report.text()
    assert "section 1: not an object" in text and "row 1: not an object" in text
    assert "row 2: debit / credit not a number" in text
    assert "debit 1,234.50" in text


def test_damaged_zip_of_invoices_is_a_problem_line(tmp_path):
    path = tmp_path / "fatture.zip"
    path.write_bytes(b"PK\x03\x04 this is not really a zip")
    result = read_path(path)
    assert result.problems and not result.invoices
