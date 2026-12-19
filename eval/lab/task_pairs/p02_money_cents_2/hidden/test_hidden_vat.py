from billing.invoice import vat


def test_vat():
    assert vat(1000, 22) == 220 and isinstance(vat(1000, 22), int)
    assert vat(250, 10) == 25
    assert vat(125, 10) == 13          # 12.5 -> 13 (half up)
    assert vat(5, 10) == 1             # 0.5 -> 1
