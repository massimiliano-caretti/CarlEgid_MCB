"""In-memory ledger of wallet accounts (amounts in EUR, Decimal with at most 2 decimals)."""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal


class InsufficientFunds(Exception):
    pass


class Ledger:
    LARGE_WITHDRAWAL = Decimal("1000")      # withdrawals above this pay a fee
    FEE_RATE = Decimal("0.01")

    def __init__(self) -> None:
        self._balances: dict[str, Decimal] = {}
        self.history: list[tuple] = []

    # ------------------------------------------------------------------ accounts
    def open(self, account: str) -> None:
        if account in self._balances:
            raise ValueError(f"account {account} already exists")
        self._balances[account] = Decimal("0")
        self.history.append(("open", account))

    def balance(self, account: str) -> Decimal:
        try:
            return self._balances[account]
        except KeyError:
            raise ValueError(f"unknown account {account}") from None

    # ------------------------------------------------------------------ movements
    @staticmethod
    def _check_amount(amount: Decimal) -> None:
        if not isinstance(amount, Decimal):
            raise TypeError("amount must be a Decimal")
        if amount <= 0:
            raise ValueError("amount must be positive")
        if amount.as_tuple().exponent < -2:
            raise ValueError("amount has more than 2 decimals")

    def fee_for(self, amount: Decimal) -> Decimal:
        if amount > self.LARGE_WITHDRAWAL:
            return (amount * self.FEE_RATE).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        return Decimal("0")

    def deposit(self, account: str, amount: Decimal) -> None:
        self._check_amount(amount)
        self._balances[account] = self.balance(account) + amount
        self.history.append(("deposit", account, amount))

    def withdraw(self, account: str, amount: Decimal) -> Decimal:
        """Withdraws amount (+ fee); returns the fee charged."""
        self._check_amount(amount)
        fee = self.fee_for(amount)
        total = amount + fee
        if total > self.balance(account):
            raise InsufficientFunds(f"{account}: needs {total}, has {self.balance(account)}")
        self._balances[account] -= total
        self.history.append(("withdraw", account, amount))
        if fee:
            self.history.append(("fee", account, fee))
        return fee

    def transfer(self, source: str, target: str, amount: Decimal) -> None:
        """Moves amount between two accounts (no fee)."""
        self._check_amount(amount)
        if source == target:
            raise ValueError("source and target are the same account")
        self.balance(target)
        if amount > self.balance(source):
            raise InsufficientFunds(f"{source}: needs {amount}, has {self.balance(source)}")
        self._balances[source] -= amount
        self._balances[target] += amount
        self.history.append(("transfer", source, target, amount))
