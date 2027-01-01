from datetime import date

import pytest

from library.catalog import Book, Catalog
from library.loans import LoanService
from library.members import Member


@pytest.fixture()
def service():
    catalog = Catalog()
    catalog.add(Book("b1", "Il barone rampante", "Calvino"))
    return LoanService(catalog)


def test_due_date_by_tier(service):
    loan = service.borrow("b1", Member("m1", "Anna", "premium"), date(2024, 1, 1))
    assert loan.due_on == date(2024, 1, 29)


def test_return(service):
    service.borrow("b1", Member("m1", "Anna"), date(2024, 1, 1))
    loan = service.return_book("b1", date(2024, 1, 10))
    assert loan.days_late == 0
