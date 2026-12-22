"""The balance store client (in memory here; every call counted)."""

MAX_ACCOUNTS = 200


class BalanceStore:
    def __init__(self, balances: dict[str, int]):
        self.balances = dict(balances)
        self.calls = 0

    def read(self, account: str) -> int:
        self.calls += 1
        return self.balances[account]

    def write(self, account: str, cents: int) -> None:
        self.calls += 1
        self.balances[account] = cents

    def read_many(self, accounts: list[str]) -> dict[str, int]:
        self._bounded(accounts)
        self.calls += 1
        return {account: self.balances[account] for account in accounts}

    def write_many(self, balances: dict[str, int]) -> None:
        self._bounded(balances)
        self.calls += 1
        self.balances.update(balances)

    @staticmethod
    def _bounded(items) -> None:
        if len(items) > MAX_ACCOUNTS:
            raise ValueError(f"at most {MAX_ACCOUNTS} accounts per call, got {len(items)}")
