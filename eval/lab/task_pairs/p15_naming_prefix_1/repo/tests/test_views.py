from api.views import get_order


def test_get_order():
    assert get_order(2)["customer"] == 1
