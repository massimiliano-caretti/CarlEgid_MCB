from pathlib import Path

import pytest

import orders
import users
from validators import is_valid_email


def test_validator():
    assert is_valid_email("a@b.it")
    assert is_valid_email("Mario.Rossi@Example.COM")
    assert not is_valid_email("senza-chiocciola.it")
    assert not is_valid_email("")
    assert not is_valid_email(None)


def test_behavior_unchanged():
    assert users.register_user("A", "A@B.it") == {"name": "A", "email": "a@b.it"}
    assert orders.create_order("x@y.com", 5) == {"email": "x@y.com", "amount": 5}
    with pytest.raises(ValueError):
        users.register_user("A", "nope")
    with pytest.raises(ValueError):
        orders.create_order("nope", 5)


def test_no_duplication():
    for name in ("users.py", "orders.py"):
        source = Path(name).read_text()
        assert "is_valid_email" in source and "fullmatch" not in source
