from datetime import date
from decimal import Decimal

from toolshed import Catalog, LendingDesk, Tool


def test_a_tool_goes_out():
    desk = LendingDesk(Catalog([Tool("DRL-01", "cordless drill", "power", Decimal("20.00"))]))
    loan = desk.checkout("acct-17", "DRL-01", date(2026, 5, 4))
    assert loan.tool_code == "DRL-01"
