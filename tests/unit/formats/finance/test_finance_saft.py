"""
I70 OECD SAF-T 2.0 (engine/formats/finance/saft.py):

  - header (company, period, software, currency), chart of accounts with opening / closing balances, customers and
    suppliers (CompanyStructure), tax table, journals and transactions with AmountStructure lines;
  - checks passing on a consistent file; each problem reported when the file is altered: unbalanced transaction,
    declared totals and counts, unknown account / customer, a date outside the period, opening + movements !=
    closing, trial balance, duplicate ids; a 1.0-style file with plain amounts;
  - identifiers masked unless asked; detection; inspect_file and the upload description; the notice.
"""

from __future__ import annotations

import asyncio
from decimal import Decimal

import pytest

from engine.formats.finance.common import NOTICE, FinanceError
from engine.formats.finance.saft import describe, read_audit_file, short_description
from tests.support.samples.finance_samples import SAFT
from tests.unit.formats.finance.test_finance_xbrl import make_context


def test_consistent_file_is_read_and_passes_the_checks():
    audit = read_audit_file(SAFT, "saft.xml")
    assert audit.header["company"] == "Rossi Srl" and audit.header["start"] == "2024-01-01"
    assert audit.header["software"] == "Contabilita Facile CF 3.1" and audit.header["currency"] == "EUR"
    assert len(audit.accounts) == 5 and audit.accounts["2000"].opening == Decimal("-2220.00")
    assert audit.customers["C1"].name == "Bianchi SpA" and audit.customers["C1"].registration == "09876543210"
    assert audit.suppliers["S1"].name == "Enel Energia" and audit.tax_codes == ["IVA 22 22% Aliquota ordinaria"]
    assert [t.id for t in audit.transactions] == ["T1", "T2"] and audit.transactions[0].debit == Decimal("1220.00")
    assert audit.issues == []
    text = describe(audit)
    assert "Checks: all passed" in text and "General ledger: 2 journals, 2 transactions, 5 lines" in text
    assert "1010 Banca [GL] std 18: opening 1,000.00 D, debits 1,220.00, credits 0.00, closing 2,220.00 D" in text
    assert "Journal VEN Vendite (S): 1 transactions" in text and "C1 Bianchi SpA, reg. 09******210" in text
    assert "01234567890" not in text and "registration 01234567890" in describe(audit, mask=False)
    assert text.rstrip().endswith(NOTICE)
    assert short_description(audit).startswith("SAF-T 2.00 of Rossi Srl, 2024-01-01 - 2024-01-31: 5 accounts")


@pytest.mark.parametrize(("old", "new", "expected"), [
    (b"<CreditAmount><Amount>220.00</Amount>", b"<CreditAmount><Amount>200.00</Amount>", "T1 (VEN) not balanced"),
    (b"<NumberOfEntries>2</NumberOfEntries>", b"<NumberOfEntries>3</NumberOfEntries>", "NumberOfEntries 3 but 2"),
    (b"<TotalDebit>2440.00</TotalDebit>", b"<TotalDebit>2000.00</TotalDebit>", "TotalDebit 2,000.00 but the lines"),
    (b"<AccountID>4000</AccountID><CreditAmount>", b"<AccountID>4999</AccountID><CreditAmount>",
     "accounts missing from the chart of accounts: 4999"),
    (b"<CustomerID>C1</CustomerID><CreditAmount>", b"<CustomerID>C9</CustomerID><CreditAmount>",
     "unknown customers: C9"),
    (b"<TransactionDate>2024-01-10</TransactionDate>", b"<TransactionDate>2024-03-10</TransactionDate>",
     "1 transactions dated outside 2024-01-01 - 2024-01-31"),
    (b"<ClosingDebitBalance>2220.00</ClosingDebitBalance>", b"<ClosingDebitBalance>2200.00</ClosingDebitBalance>",
     "opening + movements differ from the closing balance: 1010"),
    (b"<OpeningDebitBalance>1000.00</OpeningDebitBalance>", b"<OpeningDebitBalance>1000.00</OpeningDebitBalance>"
                                                            b"<OpeningCreditBalance>5.00</OpeningCreditBalance>",
     "the opening trial balance does not add up to zero"),
    (b"<TransactionID>T2</TransactionID>", b"<TransactionID>T1</TransactionID>", "transaction ids repeated: T1"),
])
def test_each_problem_is_reported(old, new, expected):
    assert old in SAFT
    audit = read_audit_file(SAFT.replace(old, new, 1), "saft.xml")
    assert any(expected in issue for issue in audit.issues), audit.issues
    assert "problems" in describe(audit)


def test_plain_amounts_and_other_variants():
    plain = SAFT.replace(b"<DebitAmount><Amount>1220.00</Amount></DebitAmount>", b"<DebitAmount>1220.00</DebitAmount>")
    audit = read_audit_file(plain.replace(b"urn:OECD:StandardAuditFile-Tax:2.00", b"urn:StandardAuditFile-Taxation-Financial:NO"))
    assert audit.transactions[0].debit == Decimal("1220.00") and not audit.issues
    with pytest.raises(FinanceError):
        read_audit_file(b"<Other/>")
    with pytest.raises(FinanceError):
        read_audit_file(b'<!DOCTYPE a [<!ENTITY x "y">]><AuditFile>&x;</AuditFile>')


def test_detection_inspect_and_upload(services, tmp_path):
    from engine.api.routes.files.files import describe_finance_upload
    from engine.formats.finance import finance_kind
    from engine.tools.files.inspect import InspectFileTool

    (tmp_path / "saft.xml").write_bytes(SAFT)
    assert finance_kind(tmp_path / "saft.xml") == "saft"
    result = asyncio.run(InspectFileTool().run({"path": str(tmp_path / "saft.xml")}, make_context(services)))
    assert result.ok and "SAF-T 2.00 file saft.xml (IT)" in result.output and NOTICE in result.output
    conversation = services.conversations.create_conversation(model="m")
    info = services.files.save_bytes(conversation["id"], "saft.xml", SAFT, origin="upload")
    described = asyncio.run(describe_finance_upload(services, info))
    assert described["description"].startswith("SAF-T 2.00 of Rossi Srl") and "checks passed" in described["description"]
