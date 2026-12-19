from api import views


def test_list_orders():
    assert [o["id"] for o in views.list_orders()] == [1, 2]
