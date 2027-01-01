import pytest

from orders.status import InvalidTransition, advance, allowed_events, can_reach

TABLE = {("new", "pay"): "paid", ("new", "cancel"): "cancelled", ("paid", "ship"): "shipped",
         ("paid", "cancel"): "refunded", ("shipped", "deliver"): "delivered", ("shipped", "lose"): "lost",
         ("delivered", "return"): "returned", ("lost", "refund"): "refunded", ("returned", "refund"): "refunded"}
STATUSES = sorted({s for s, _ in TABLE} | set(TABLE.values()))
EVENTS = sorted({e for _, e in TABLE})


def _reach(status):
    seen, stack = {status}, [status]
    while stack:
        current = stack.pop()
        for (s, _e), after in TABLE.items():
            if s == current and after not in seen:
                seen.add(after)
                stack.append(after)
    return seen


def test_every_status_and_event():
    for status in STATUSES:
        for event in EVENTS:
            if (status, event) in TABLE:
                assert advance(status, event) == TABLE[(status, event)], (status, event)
            else:
                with pytest.raises(InvalidTransition):
                    advance(status, event)


def test_cancelled_orders_are_never_shipped():
    with pytest.raises(InvalidTransition):
        advance("cancelled", "ship")
    with pytest.raises(InvalidTransition):
        advance("refunded", "pay")


def test_allowed_events():
    for status in STATUSES:
        assert allowed_events(status) == sorted(e for s, e in TABLE if s == status), status


def test_can_reach():
    for status in STATUSES:
        reach = _reach(status)
        for target in STATUSES:
            assert can_reach(status, target) is (target in reach), (status, target)
