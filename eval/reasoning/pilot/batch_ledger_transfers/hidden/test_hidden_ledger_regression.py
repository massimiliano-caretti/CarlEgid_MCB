from ledger.apply import apply_transfers
from ledger.store import BalanceStore


def test_untouched_accounts_stay_and_input_is_kept():
    store = BalanceStore({"a": 5, "b": 7, "c": 9})
    day = [("a", -5), ("a", -1), ("b", 3)]
    kept = list(day)
    assert apply_transfers(store, day) == [1]
    assert store.balances == {"a": 0, "b": 10, "c": 9} and day == kept
