"""
Review round 10, engine/formats/finance: OFX amounts are machine numbers ("50.000" is fifty), IBANs inside movement texts are
masked (also when written in groups of four), an invoice is never settled twice by the multi-invoice rule, and a BIC
of any ISO country is accepted.
"""

from __future__ import annotations

from decimal import Decimal

from engine.formats.finance.bank import (Movement, Statement, describe_matching, describe_statements, mask_ibans,
                                 match_movements, read_bank_bytes)
from engine.formats.finance.common import bic_problem
from tests.support.samples.finance_samples import OFX

IBAN = "IT60X0542811101000000123456"


def test_ofx_amounts_with_three_decimals_are_not_thousands():
    data = OFX.replace(b"<TRNAMT>-269.50", b"<TRNAMT>-50.000").replace(b"<BALAMT>1950.50", b"<BALAMT>1220.000")
    _kind, statements = read_bank_bytes(data, ".ofx")
    amounts = [m.amount for m in statements[0].movements]
    assert amounts == [Decimal("1220.00"), Decimal("-50.000")]
    assert statements[0].closing == Decimal("1220.000")


def test_ofx_comma_decimal_mark():
    data = OFX.replace(b"<TRNAMT>-269.50", b"<TRNAMT>-269,50")
    _kind, statements = read_bank_bytes(data, ".ofx")
    assert statements[0].movements[1].amount == Decimal("-269.50")


def test_ibans_in_movement_texts_are_masked():
    spaced = "IT60 X054 2811 1010 0000 0123 456"
    statement = Statement("test", movements=[Movement("2024-01-10", Decimal("10"), "EUR",
                                                      description=f"bonifico da {IBAN} rif {spaced}")])
    statement.issues.append(f"counterparty {IBAN} unknown")
    text = describe_statements("test", [statement])
    assert IBAN not in text and spaced not in text and "IT60...3456" in text
    assert IBAN in describe_statements("test", [statement], mask=False)
    assert mask_ibans(f"x {spaced} y") == "x IT60...3456 y"


def test_matching_output_masks_ibans():
    movement = Movement("2024-01-10", Decimal("-5"), "EUR", description=f"pagamento {IBAN}")
    text = describe_matching(match_movements([movement], []))
    assert IBAN not in text


def test_an_invoice_is_not_settled_twice_by_the_multi_invoice_rule():
    invoices = [{"number": "FT-101", "amount": "100.00"}, {"number": "FT-102", "amount": "50.00"}]
    movements = [Movement("2024-02-01", Decimal("150"), "EUR", description="saldo FT-101 FT-102"),
                 Movement("2024-02-02", Decimal("150"), "EUR", description="saldo FT-101 FT-102 (duplicato)")]
    result = match_movements(movements, invoices)
    settled = [invoice["number"] for _m, found, *_ in result["matches"] for invoice in found]
    assert sorted(settled) == ["FT-101", "FT-102"]
    assert result["unmatched_movements"] == [movements[1]]


def test_bic_of_any_iso_country_is_accepted():
    assert bic_problem("BNMXMXMMXXX") == ""          # Mexico
    assert bic_problem("SBININBB") == ""             # India
    assert "unknown country" in bic_problem("ABCDQQ12")


# --------------------------------------------------------------------------- review 2026-10-29

def test_payment_order_amounts_are_parsed_strictly():
    import re
    from datetime import datetime

    from engine.formats.finance.bank.pain001_writer import build_pain001, strict_amount

    order = {"debtor": {"name": "ACME", "iban": IBAN}, "execution_date": "2030-01-02",
             "payments": [{"name": "Bob", "iban": "DE89370400440532013000", "amount": "250.500"}]}
    data, errors, _notes = build_pain001(order, datetime(2026, 10, 29))
    assert data == b"" and "not unambiguous" in errors[0]          # never written as 250500.00
    order["payments"][0]["amount"] = "1.234,5"
    data, errors, _notes = build_pain001(order, datetime(2026, 10, 29))
    assert errors == [] and re.findall(rb"<InstdAmt[^>]*>([^<]*)", data) == [b"1234.50"]
    assert [strict_amount(t) for t in ("250,50", "1,234.56", "1.234", "12,345.678", "1.2.3")] == [
        Decimal("250.50"), Decimal("1234.56"), None, None, None]


def test_xbrl_duplicates_one_rounding_step_apart_are_flagged():
    from engine.formats.finance.xbrl import read_instance

    def instance(second: str, decimals: str = "-3") -> bytes:
        return (b'<xbrli:xbrl xmlns:xbrli="http://www.xbrl.org/2003/instance" xmlns:c="http://x/itcc">'
                b'<xbrli:context id="c"><xbrli:entity><xbrli:identifier scheme="s">1</xbrli:identifier>'
                b'</xbrli:entity><xbrli:period><xbrli:instant>2023-12-31</xbrli:instant></xbrli:period>'
                b'</xbrli:context><xbrli:unit id="u"><xbrli:measure>iso4217:EUR</xbrli:measure></xbrli:unit>'
                b'<c:TotaleAttivo contextRef="c" unitRef="u" decimals="-3">1234000</c:TotaleAttivo>'
                b'<c:TotaleAttivo contextRef="c" unitRef="u" decimals="' + decimals.encode() + b'">' +
                second.encode() + b'</c:TotaleAttivo></xbrli:xbrl>')

    assert any("duplicate facts" in i for i in read_instance(instance("1235000")).issues)
    assert not any("duplicate facts" in i for i in read_instance(instance("1234000")).issues)
    assert not any("duplicate facts" in i for i in read_instance(instance("1234200", "0")).issues)


def test_qif_account_block_is_not_a_transaction():
    from engine.formats.finance.bank.qif import read_qif

    statement = read_qif("!Account\nNChecking\nTBank\n^\n!Type:Bank\nD01/02/2024\nT-10.00\nPshop\n^\n")[0]
    assert statement.issues == [] and len(statement.movements) == 1
    assert statement.movements[0].amount == Decimal("-10.00") and statement.declared["account"] == "Checking"
