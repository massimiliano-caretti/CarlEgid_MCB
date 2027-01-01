from datetime import date
from decimal import Decimal

import pytest

from library import policy
from library.catalog import Book, Catalog
from library.loans import Loan, LoanService
from library.members import Member
from library.receipts import format_receipt


def test_constants():
    assert policy.LATE_FEE_PER_DAY == Decimal("0.25")
    assert policy.GRACE_DAYS == 2
    assert policy.MAX_LATE_FEE == Decimal("10.00")


@pytest.mark.parametrize("days, tier, fee", [
    (0, "standard", "0"), (1, "standard", "0"), (2, "standard", "0"),
    (3, "standard", "0.75"), (10, "standard", "2.50"), (39, "standard", "9.75"),
    (40, "standard", "10.00"), (365, "standard", "10.00"),
    (2, "premium", "0"), (3, "premium", "0.38"), (5, "premium", "0.63"), (100, "premium", "10.00"),
    (79, "premium", "9.88"),
])
def test_late_fee(days, tier, fee):
    value = policy.late_fee(days, tier)
    assert isinstance(value, Decimal)
    assert value == Decimal(fee)


def _service():
    catalog = Catalog()
    catalog.add(Book("b1", "Le città invisibili", "Calvino"))
    return LoanService(catalog), catalog


def test_return_stores_fee():
    service, catalog = _service()
    service.borrow("b1", Member("m1", "Anna"), date(2024, 1, 1))        # due 2024-01-15
    loan = service.return_book("b1", date(2024, 1, 25))                  # 10 days late
    assert loan.fee == Decimal("2.50")
    assert "Late fee: €2.50" in format_receipt(loan, catalog)


def test_no_fee_line_when_on_time():
    service, catalog = _service()
    service.borrow("b1", Member("m1", "Anna"), date(2024, 1, 1))
    loan = service.return_book("b1", date(2024, 1, 16))                  # 1 day late, grace
    assert loan.fee == Decimal("0")
    assert "Late fee" not in format_receipt(loan, catalog)


def test_loan_default_fee():
    loan = Loan("b1", Member("m1", "Anna"), date(2024, 1, 1), date(2024, 1, 15))
    assert loan.fee == 0
