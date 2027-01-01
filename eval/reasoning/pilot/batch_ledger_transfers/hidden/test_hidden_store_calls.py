import math
import random

from ledger.apply import apply_transfers
from ledger.store import MAX_ACCOUNTS, BalanceStore


def _reference(balances, transfers):
    balances, rejected = dict(balances), []
    for index, (account, delta) in enumerate(transfers):
        if balances[account] + delta < 0:
            rejected.append(index)
        else:
            balances[account] += delta
    return balances, rejected


def _day(seed, accounts, transfers):
    rng = random.Random(seed)
    names = [f"IT{i:06d}" for i in range(accounts)]
    balances = {name: rng.randrange(0, 5_000) for name in names}
    day = [(rng.choice(names), rng.randrange(-3_000, 3_000)) for _ in range(transfers)]
    return balances, day


def _check(balances, day):
    store = BalanceStore(balances)
    expected_balances, expected_rejected = _reference(balances, day)
    assert apply_transfers(store, day) == expected_rejected
    assert store.balances == expected_balances
    touched = len({account for account, _ in day})
    assert store.calls <= 2 * math.ceil(touched / MAX_ACCOUNTS)


def test_fifty_thousand_transfers():
    _check(*_day(5, 3_000, 50_000))


def test_the_same_account_many_times_in_a_row():
    _check({"a": 10, "b": 0}, [("a", -6), ("a", -6), ("b", 5), ("a", 2), ("a", -6), ("b", -5), ("b", -1)])


def test_small_days():
    _check({"a": 1}, [])
    _check(*_day(9, 401, 2_000))
