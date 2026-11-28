from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from library import policy
from library.catalog import Catalog
from library.members import Member


@dataclass
class Loan:
    book_id: str
    member: Member
    borrowed_on: date
    due_on: date
    returned_on: date | None = None
    fee: Decimal = Decimal("0")

    @property
    def days_late(self) -> int:
        end = self.returned_on or date.today()
        return max(0, (end - self.due_on).days)


class LoanService:
    def __init__(self, catalog: Catalog) -> None:
        self.catalog = catalog
        self.active: dict[str, Loan] = {}

    def borrow(self, book_id: str, member: Member, on: date) -> Loan:
        self.catalog.get(book_id)
        if book_id in self.active:
            raise ValueError(f"book {book_id} is already on loan")
        count = sum(1 for loan in self.active.values() if loan.member.id == member.id)
        if count >= policy.MAX_ACTIVE_LOANS[member.tier]:
            raise ValueError(f"member {member.id} reached the loan limit")
        loan = Loan(book_id, member, on, on + timedelta(days=policy.loan_days(member.tier)))
        self.active[book_id] = loan
        return loan

    def return_book(self, book_id: str, on: date) -> Loan:
        loan = self.active.pop(book_id)
        loan.returned_on = on
        loan.fee = policy.late_fee(loan.days_late, loan.member.tier)
        return loan
