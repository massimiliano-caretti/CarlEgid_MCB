from orders.status import advance


def test_the_happy_path():
    status = "new"
    for event in ("pay", "ship", "deliver"):
        status = advance(status, event)
    assert status == "delivered"


def test_cancel_before_paying():
    assert advance("new", "cancel") == "cancelled"
