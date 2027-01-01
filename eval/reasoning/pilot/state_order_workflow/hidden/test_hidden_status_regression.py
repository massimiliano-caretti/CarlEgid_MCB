import pytest

from orders.status import InvalidTransition, advance


def test_unknown_event_still_refused():
    with pytest.raises(InvalidTransition):
        advance("new", "teleport")
    assert advance("paid", "cancel") == "refunded"
