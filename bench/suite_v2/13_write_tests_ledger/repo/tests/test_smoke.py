from decimal import Decimal

from wallet import Ledger


def test_smoke():
    ledger = Ledger()
    ledger.open("a")
    ledger.deposit("a", Decimal("10"))
    assert ledger.balance("a") == Decimal("10")
