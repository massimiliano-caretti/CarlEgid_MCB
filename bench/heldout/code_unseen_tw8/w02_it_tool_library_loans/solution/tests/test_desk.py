from datetime import date, timedelta
from decimal import Decimal

import pytest

from toolshed import (AccountBlocked, Catalog, DuplicateTool, ExtensionRefused, LendingDesk, LoanTooLong, NotOnLoan,
                      Tool, ToolOnLoan, TooManyLoans, UnknownTool)

START = date(2026, 5, 4)


def make_desk():
    return LendingDesk(Catalog([
        Tool("drl-01", "cordless drill", "power", Decimal("20.00")),
        Tool("SAW-02", "circular saw", "power", Decimal("30.00"), max_days=3),
        Tool("LAD-03", "ladder", "access", Decimal("10.00"), max_days=10),
        Tool("SND-04", "sander", "power", Decimal("15.00")),
        Tool("TIL-05", "tile cutter", "masonry", Decimal("25.00")),
    ]))


def test_catalog_codes():
    catalog = make_desk().catalog
    assert catalog.get("DRL-01").code == "DRL-01"
    assert catalog.get(" drl-01 ").name == "cordless drill"
    assert [t.code for t in catalog.in_category("power")] == ["DRL-01", "SAW-02", "SND-04"]
    with pytest.raises(DuplicateTool):
        catalog.add(Tool("Saw-02", "another saw", "power", Decimal("5")))
    with pytest.raises(UnknownTool):
        catalog.get("XYZ-99")


def test_checkout_due_dates():
    desk = make_desk()
    assert desk.checkout("acct-1", "drl-01", START).due == START + timedelta(days=7)
    assert desk.checkout("acct-1", "SAW-02", START).due == START + timedelta(days=3)       # default capped
    assert desk.checkout("acct-2", "LAD-03", START, days=10).due == START + timedelta(days=10)
    with pytest.raises(LoanTooLong):
        desk.checkout("acct-2", "SND-04", START, days=15)
    with pytest.raises(ToolOnLoan):
        desk.checkout("acct-3", "DRL-01", START)


def test_at_most_three_loans():
    desk = make_desk()
    for code in ("DRL-01", "SAW-02", "LAD-03"):
        desk.checkout("acct-1", code, START)
    with pytest.raises(TooManyLoans):
        desk.checkout("acct-1", "SND-04", START)
    desk.checkout("acct-2", "SND-04", START)


def test_overdue_account_is_blocked():
    desk = make_desk()
    desk.checkout("acct-1", "SAW-02", START)                                  # due START + 3
    desk.checkout("acct-1", "DRL-01", START + timedelta(days=3))              # on the due day: fine
    with pytest.raises(AccountBlocked):
        desk.checkout("acct-1", "LAD-03", START + timedelta(days=4))


def test_return_and_late_fee():
    desk = make_desk()
    desk.checkout("acct-1", "DRL-01", START)
    on_time = desk.give_back("DRL-01", START + timedelta(days=7))
    assert (on_time.late_days, on_time.fee, on_time.refund) == (0, Decimal("0.00"), Decimal("20.00"))
    desk.checkout("acct-1", "drl-01", START)                                  # available again
    late = desk.give_back("DRL-01", START + timedelta(days=10))
    assert (late.late_days, late.fee, late.refund) == (3, Decimal("4.50"), Decimal("15.50"))
    desk.checkout("acct-2", "LAD-03", START)
    very_late = desk.give_back("LAD-03", START + timedelta(days=30))
    assert (very_late.fee, very_late.refund) == (Decimal("10.00"), Decimal("0.00"))
    assert [loan.returned_on for loan in desk.history("acct-1")] == [START + timedelta(days=7),
                                                                     START + timedelta(days=10)]
    with pytest.raises(NotOnLoan):
        desk.give_back("DRL-01", START)


def test_extension():
    desk = make_desk()
    desk.checkout("acct-1", "DRL-01", START)
    loan = desk.extend("DRL-01", START + timedelta(days=7), days=7)           # on the due day
    assert loan.due == START + timedelta(days=14) and loan.extended
    with pytest.raises(ExtensionRefused):
        desk.extend("DRL-01", START + timedelta(days=8), days=1)
    desk.checkout("acct-2", "LAD-03", START, days=5)
    with pytest.raises(ExtensionRefused):
        desk.extend("LAD-03", START + timedelta(days=6))                       # overdue
    with pytest.raises(NotOnLoan):
        desk.extend("TIL-05", START)


def test_overdue_list_by_due_date():
    desk = make_desk()
    desk.checkout("acct-1", "TIL-05", START, days=2)
    desk.checkout("acct-2", "DRL-01", START, days=5)
    desk.checkout("acct-3", "LAD-03", START, days=8)
    assert [loan.tool_code for loan in desk.overdue(START + timedelta(days=7))] == ["TIL-05", "DRL-01"]
