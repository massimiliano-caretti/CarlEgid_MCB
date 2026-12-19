from billing.invoice import discount


def test_discount():
    assert discount(1000, 10) == 900 and isinstance(discount(1000, 10), int)
    assert discount(125, 10) == 112    # 12.5 off -> 13 off (half up)
    assert discount(5, 10) == 4
