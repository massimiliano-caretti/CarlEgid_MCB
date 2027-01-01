import pytest

from shop.errors import AppError
from shop.users import make_user


def test_refused():
    with pytest.raises(AppError) as caught:
        make_user("ann", "ann.example.org")
    assert caught.value.code == "bad_email"


def test_ok():
    assert make_user("ann", "a@b.c")["email"] == "a@b.c"
