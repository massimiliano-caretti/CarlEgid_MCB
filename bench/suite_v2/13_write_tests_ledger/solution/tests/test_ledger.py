from decimal import Decimal

import pytest

from wallet import InsufficientFunds, Ledger

D = Decimal


@pytest.fixture()
def ledger():
    ledger = Ledger()
    ledger.open("a")
    ledger.open("b")
    return ledger


def test_open(ledger):
    assert ledger.balance("a") == D("0")
    assert ledger.history[:2] == [("open", "a"), ("open", "b")]
    with pytest.raises(ValueError):
        ledger.open("a")


def test_unknown_account(ledger):
    with pytest.raises(ValueError):
        ledger.balance("zzz")
    with pytest.raises(ValueError):
        ledger.deposit("zzz", D("1"))


def test_deposit(ledger):
    ledger.deposit("a", D("10.50"))
    assert ledger.balance("a") == D("10.50")
    assert ledger.history[-1] == ("deposit", "a", D("10.50"))


@pytest.mark.parametrize("amount", [D("0"), D("-1"), D("0.001")])
def test_bad_amounts(ledger, amount):
    with pytest.raises(ValueError):
        ledger.deposit("a", amount)


def test_amount_type(ledger):
    with pytest.raises(TypeError):
        ledger.deposit("a", 10)


def test_withdraw_small_no_fee(ledger):
    ledger.deposit("a", D("2000"))
    assert ledger.withdraw("a", D("1000")) == D("0")
    assert ledger.balance("a") == D("1000")
    assert ledger.history[-1] == ("withdraw", "a", D("1000"))


def test_withdraw_large_fee(ledger):
    ledger.deposit("a", D("3000"))
    assert ledger.withdraw("a", D("1500")) == D("15.00")
    assert ledger.balance("a") == D("1485.00")
    assert ledger.history[-2:] == [("withdraw", "a", D("1500")), ("fee", "a", D("15.00"))]


def test_fee_rounding_half_up(ledger):
    ledger.deposit("a", D("3000"))
    assert ledger.withdraw("a", D("1000.50")) == D("10.01")


def test_withdraw_whole_balance(ledger):
    ledger.deposit("a", D("50"))
    ledger.withdraw("a", D("50"))
    assert ledger.balance("a") == D("0")


def test_insufficient_funds_including_fee(ledger):
    ledger.deposit("a", D("1010"))
    with pytest.raises(InsufficientFunds):
        ledger.withdraw("a", D("1001"))          # 1001 + 10.01 > 1010
    assert ledger.balance("a") == D("1010")


def test_transfer(ledger):
    ledger.deposit("a", D("100"))
    ledger.transfer("a", "b", D("100"))
    assert (ledger.balance("a"), ledger.balance("b")) == (D("0"), D("100"))
    assert ledger.history[-1] == ("transfer", "a", "b", D("100"))


def test_transfer_errors(ledger):
    ledger.deposit("a", D("10"))
    with pytest.raises(ValueError):
        ledger.transfer("a", "a", D("1"))
    with pytest.raises(ValueError):
        ledger.transfer("a", "nobody", D("1"))
    with pytest.raises(InsufficientFunds):
        ledger.transfer("a", "b", D("11"))
    assert ledger.balance("a") == D("10")
