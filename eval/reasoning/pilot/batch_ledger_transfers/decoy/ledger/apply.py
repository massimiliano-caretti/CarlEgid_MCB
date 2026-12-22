"""The obvious batching (a decoy, never shown to the agent): every transfer is judged on the balances read in bulk
before the day, so a transfer does not see the earlier ones on the same account."""

from ledger.store import MAX_ACCOUNTS


def apply_transfers(store, transfers: list[tuple[str, int]]) -> list[int]:
    accounts = list(dict.fromkeys(account for account, _ in transfers))
    read: dict[str, int] = {}
    for start in range(0, len(accounts), MAX_ACCOUNTS):
        read.update(store.read_many(accounts[start:start + MAX_ACCOUNTS]))
    rejected, final = [], dict(read)
    for index, (account, delta) in enumerate(transfers):
        if read[account] + delta < 0:
            rejected.append(index)
            continue
        final[account] = read[account] + delta
    for start in range(0, len(accounts), MAX_ACCOUNTS):
        store.write_many({account: final[account] for account in accounts[start:start + MAX_ACCOUNTS]})
    return rejected
