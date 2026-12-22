"""The lending desk: loans, renewals, returns and late fees."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from .inventory import Item, Member


class LendingError(Exception):
    """A loan, renewal or return that the desk refuses."""


@dataclass
class Loan:
    item: Item
    member: Member
    start: date
    due: date
    renewals: int = 0


class Desk:
    LOAN_DAYS = {"book": 21, "dvd": 7, "tool": 3}
    DAILY_FEE = {"book": Decimal("0.20"), "dvd": Decimal("1.00"), "tool": Decimal("2.50")}
    FEE_CAP = Decimal("15.00")
    GRACE_DAYS = 2
    MAX_RENEWALS = 1
    FEE_LIMIT = Decimal("5.00")

    def __init__(self) -> None:
        self._loans: dict[str, Loan] = {}
        self._fees: dict[str, Decimal] = {}

    # -- queries -------------------------------------------------------
    def loans_of(self, member: Member) -> list[Loan]:
        return [loan for loan in self._loans.values() if loan.member.member_id == member.member_id]

    def outstanding_fees(self, member: Member) -> Decimal:
        return self._fees.get(member.member_id, Decimal("0.00"))

    def overdue(self, on: date) -> list[Loan]:
        """Loans past their due date on `on`, oldest due date first."""
        late = [loan for loan in self._loans.values() if on > loan.due]
        return sorted(late, key=lambda loan: (loan.due, loan.item.code))

    # -- operations ----------------------------------------------------
    def lend(self, item: Item, member: Member, on: date) -> Loan:
        if item.reference_only:
            raise LendingError(f"{item.title} cannot leave the library")
        if member.blocked:
            raise LendingError(f"card {member.member_id} is blocked")
        if item.code in self._loans:
            raise LendingError(f"{item.code} is already on loan")
        if len(self.loans_of(member)) >= member.max_loans:
            raise LendingError("loan limit reached")
        if self.outstanding_fees(member) > self.FEE_LIMIT:
            raise LendingError("unpaid fees above the limit")
        due = on + timedelta(days=self.LOAN_DAYS[item.kind])
        loan = Loan(item=item, member=member, start=on, due=due)
        self._loans[item.code] = loan
        return loan

    def renew(self, item: Item, on: date) -> date:
        loan = self._loans.get(item.code)
        if loan is None:
            raise LendingError(f"{item.code} is not on loan")
        if loan.renewals >= self.MAX_RENEWALS:
            raise LendingError("no renewals left")
        if on > loan.due:
            raise LendingError("an overdue loan cannot be renewed")
        loan.due = loan.due + timedelta(days=self.LOAN_DAYS[item.kind])
        loan.renewals += 1
        return loan.due

    def late_fee(self, loan: Loan, returned_on: date) -> Decimal:
        """Fee for every late day, charged only past the grace days, capped."""
        days_late = (returned_on - loan.due).days
        if days_late <= self.GRACE_DAYS:
            return Decimal("0.00")
        fee = self.DAILY_FEE[loan.item.kind] * days_late
        return min(fee, self.FEE_CAP)

    def give_back(self, item: Item, on: date) -> Decimal:
        loan = self._loans.pop(item.code, None)
        if loan is None:
            raise LendingError(f"{item.code} is not on loan")
        fee = self.late_fee(loan, on)
        if fee:
            key = loan.member.member_id
            self._fees[key] = self._fees.get(key, Decimal("0.00")) + fee
        return fee

    def pay(self, member: Member, amount: Decimal) -> Decimal:
        """Pay towards the fees; returns what is still owed."""
        if amount <= 0:
            raise ValueError("payment must be positive")
        owed = self.outstanding_fees(member)
        if amount > owed:
            raise ValueError("payment larger than the fees owed")
        self._fees[member.member_id] = owed - amount
        return self._fees[member.member_id]
