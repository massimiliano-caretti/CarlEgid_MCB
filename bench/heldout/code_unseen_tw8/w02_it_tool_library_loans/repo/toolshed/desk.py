"""The lending desk: loans of catalogue tools to member accounts.

- a loan lasts DEFAULT_DAYS (or the tool's max_days when shorter) unless the member asks for a number of days, which
  may not exceed the tool's max_days; it is due `days` days after the start;
- an account holds at most MAX_ACTIVE_LOANS tools at once, and cannot borrow while one of its loans is overdue;
- a return after the due date costs LATE_FEE_PER_DAY per late day, taken from the deposit (never more than the
  deposit); the rest of the deposit is refunded;
- a loan can be extended once, by up to EXTENSION_DAYS, before it is overdue and within the tool's max_days.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal

from toolshed.catalog import Catalog, normalise_code

DEFAULT_DAYS = 7
MAX_ACTIVE_LOANS = 3
LATE_FEE_PER_DAY = Decimal("1.50")
EXTENSION_DAYS = 7


class ToolOnLoan(RuntimeError):
    pass


class NotOnLoan(RuntimeError):
    pass


class TooManyLoans(RuntimeError):
    pass


class AccountBlocked(RuntimeError):
    pass


class LoanTooLong(ValueError):
    pass


class ExtensionRefused(RuntimeError):
    pass


@dataclass
class Loan:
    tool_code: str
    account: str
    start: date
    due: date
    extended: bool = False
    returned_on: date | None = None
    fee: Decimal = Decimal("0.00")


@dataclass
class Receipt:
    loan: Loan
    late_days: int
    fee: Decimal
    refund: Decimal


@dataclass
class LendingDesk:
    catalog: Catalog
    _active: dict[str, Loan] = field(default_factory=dict)
    _closed: list[Loan] = field(default_factory=list)

    def active_loans(self, account: str) -> list[Loan]:
        return [loan for loan in self._active.values() if loan.account == account]

    def checkout(self, account: str, code: str, start: date, days: int | None = None) -> Loan:
        tool = self.catalog.get(code)
        if tool.code in self._active:
            raise ToolOnLoan(tool.code)
        active = self.active_loans(account)
        if any(loan.due < start for loan in active):
            raise AccountBlocked(f"{account} has an overdue loan")
        if len(active) >= MAX_ACTIVE_LOANS:
            raise TooManyLoans(account)
        days = min(DEFAULT_DAYS, tool.max_days) if days is None else days
        if days < 1:
            raise ValueError("a loan lasts at least one day")
        if days > tool.max_days:
            raise LoanTooLong(f"{tool.code} goes out for at most {tool.max_days} days")
        loan = Loan(tool.code, account, start, start + timedelta(days=days))
        self._active[tool.code] = loan
        return loan

    def give_back(self, code: str, on: date) -> Receipt:
        key = normalise_code(code)
        if key not in self._active:
            raise NotOnLoan(key)
        loan = self._active.pop(key)
        deposit = self.catalog.get(key).deposit
        late_days = max(0, (on - loan.due).days)
        fee = min(LATE_FEE_PER_DAY * late_days, deposit)
        loan.returned_on, loan.fee = on, fee
        self._closed.append(loan)
        return Receipt(loan, late_days, fee, deposit - fee)

    def extend(self, code: str, today: date, days: int = EXTENSION_DAYS) -> Loan:
        key = normalise_code(code)
        if key not in self._active:
            raise NotOnLoan(key)
        loan = self._active[key]
        if loan.extended:
            raise ExtensionRefused("a loan is extended only once")
        if today > loan.due:
            raise ExtensionRefused("the loan is already overdue")
        if not 1 <= days <= EXTENSION_DAYS:
            raise ExtensionRefused(f"an extension is 1 to {EXTENSION_DAYS} days")
        new_due = loan.due + timedelta(days=days)
        if (new_due - loan.start).days > self.catalog.get(key).max_days:
            raise ExtensionRefused("longer than the tool's longest loan")
        loan.due, loan.extended = new_due, True
        return loan

    def overdue(self, today: date) -> list[Loan]:
        return sorted((loan for loan in self._active.values() if loan.due < today), key=lambda loan: loan.due)

    def history(self, account: str) -> list[Loan]:
        return [loan for loan in self._closed if loan.account == account]
