from datetime import date

import pytest

from library.catalog import Book, Catalog
from library.loans import LoanService
from library.members import Member
from library.receipts import format_receipt


def _service():
    catalog = Catalog()
    for i in range(10):
        catalog.add(Book(f"b{i}", f"Title {i}", "Author"))
    return LoanService(catalog), catalog


def test_loan_limit():
    service, _ = _service()
    member = Member("m1", "Anna")
    for i in range(3):
        service.borrow(f"b{i}", member, date(2024, 1, 1))
    with pytest.raises(ValueError):
        service.borrow("b5", member, date(2024, 1, 1))


def test_receipt_lines():
    service, catalog = _service()
    service.borrow("b1", Member("m1", "Anna"), date(2024, 1, 1))
    loan = service.return_book("b1", date(2024, 1, 5))
    assert format_receipt(loan, catalog).splitlines() == [
        "Book: Title 1 (Author)", "Member: Anna", "Borrowed: 2024-01-01", "Due: 2024-01-15", "Returned: 2024-01-05"]


def test_double_borrow():
    service, _ = _service()
    service.borrow("b1", Member("m1", "Anna"), date(2024, 1, 1))
    with pytest.raises(ValueError):
        service.borrow("b1", Member("m2", "Bruno"), date(2024, 1, 2))
