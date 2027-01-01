from ledger.apply import apply_transfers
from ledger.store import BalanceStore


def test_a_transfer_that_overdraws_is_rejected():
    store = BalanceStore({"a": 100, "b": 0})
    assert apply_transfers(store, [("a", -30), ("b", -1), ("b", 50)]) == [1]
    assert store.balances == {"a": 70, "b": 50}
