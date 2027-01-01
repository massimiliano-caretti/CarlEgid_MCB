import pytest

from shop.errors import AppError
from shop.orders import make_order


@pytest.mark.parametrize("quantity", [0, -3])
def test_refused(quantity):
    with pytest.raises(AppError) as caught:
        make_order("pen", quantity)
    assert caught.value.code == "bad_quantity"


def test_still_works():
    assert make_order("pen", 1)["quantity"] == 1
