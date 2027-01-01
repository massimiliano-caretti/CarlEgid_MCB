from api import views


def test_get_customer():
    assert views.get_customer(2) == {"id": 2, "name": "Bruno"}
    assert views.get_customer(9) is None
