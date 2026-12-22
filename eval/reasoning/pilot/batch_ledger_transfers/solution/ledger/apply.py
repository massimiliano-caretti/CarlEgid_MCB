"""The day's transfers."""

from ledger.store import MAX_ACCOUNTS


def _chunks(items: list, size: int):
    for start in range(0, len(items), size):
        yield items[start:start + size]


def apply_transfers(store, transfers: list[tuple[str, int]]) -> list[int]:
    """transfers: (account, delta in cents) in time order. A transfer that would make its account's balance negative
    is rejected and leaves the account as it is. Returns the indexes of the rejected transfers.

    Each touched account is read once (bulk reads), the transfers are applied IN ORDER to those balances in memory
    (every transfer sees the ones before it), and the changed balances are written back in bulk at the end."""
    accounts = list(dict.fromkeys(account for account, _ in transfers))
    balances: dict[str, int] = {}
    for chunk in _chunks(accounts, MAX_ACCOUNTS):
        balances.update(store.read_many(chunk))
    rejected = []
    for index, (account, delta) in enumerate(transfers):
        if balances[account] + delta < 0:
            rejected.append(index)
            continue
        balances[account] += delta
    for chunk in _chunks(accounts, MAX_ACCOUNTS):
        store.write_many({account: balances[account] for account in chunk})
    return rejected
