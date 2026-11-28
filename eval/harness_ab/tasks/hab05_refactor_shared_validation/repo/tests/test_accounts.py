import pytest

from accounts.profile import change_email
from accounts.signup import register


def test_register_and_duplicate():
    users = {}
    register(users, "Ann", "Ann@Example.org")
    with pytest.raises(ValueError):
        register(users, "Ann", "ann@example.org")


def test_change_email():
    assert change_email({"email": "a@b.io"}, " New@Mail.com ")["email"] == "new@mail.com"
    with pytest.raises(ValueError):
        change_email({"email": "a@b.io"}, "not-an-address")
