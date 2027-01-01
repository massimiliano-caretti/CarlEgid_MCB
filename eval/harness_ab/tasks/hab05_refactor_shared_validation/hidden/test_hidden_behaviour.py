import pytest

from accounts.profile import change_email
from accounts.signup import register


@pytest.mark.parametrize("address", ["x@y.it", "a.b-c@d-e.f.org", "UP@CASE.COM"])
def test_valid_addresses(address):
    assert register({}, "N", address)["email"] == address.lower()
    assert change_email({}, address)["email"] == address.lower()


@pytest.mark.parametrize("address", ["", "a@", "@b.com", "a@b.c", "a b@c.de"])
def test_invalid_addresses(address):
    with pytest.raises(ValueError):
        register({}, "N", address)
    with pytest.raises(ValueError):
        change_email({}, address)
