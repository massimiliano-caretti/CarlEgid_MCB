"""The day's transfers."""


def apply_transfers(store, transfers: list[tuple[str, int]]) -> list[int]:
    """transfers: (account, delta in cents) in time order. A transfer that would make its account's balance negative
    is rejected and leaves the account as it is. Returns the indexes of the rejected transfers."""
    rejected = []
    for index, (account, delta) in enumerate(transfers):
        balance = store.read(account)
        if balance + delta < 0:
            rejected.append(index)
            continue
        store.write(account, balance + delta)
    return rejected
