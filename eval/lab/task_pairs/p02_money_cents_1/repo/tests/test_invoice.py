from billing.invoice import subtotal


def test_subtotal():
    assert subtotal([(250, 2), (99, 1)]) == 599
