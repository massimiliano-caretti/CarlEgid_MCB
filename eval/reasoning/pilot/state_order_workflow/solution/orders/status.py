"""An order's status (docs/workflow.md): a finite state machine, one table."""

TRANSITIONS: dict[tuple[str, str], str] = {
    ("new", "pay"): "paid", ("new", "cancel"): "cancelled",
    ("paid", "ship"): "shipped", ("paid", "cancel"): "refunded",
    ("shipped", "deliver"): "delivered", ("shipped", "lose"): "lost",
    ("delivered", "return"): "returned",
    ("lost", "refund"): "refunded", ("returned", "refund"): "refunded",
}


class InvalidTransition(Exception):
    """The event is not allowed in the order's current status."""


def advance(status: str, event: str) -> str:
    """The order's status after the event; InvalidTransition when the workflow does not allow it."""
    try:
        return TRANSITIONS[(status, event)]
    except KeyError:
        raise InvalidTransition(f"{event!r} is not allowed when the order is {status!r}") from None


def allowed_events(status: str) -> list[str]:
    return sorted(event for (state, event) in TRANSITIONS if state == status)


def can_reach(status: str, target: str) -> bool:
    """Whether some sequence of events leads from status to target (breadth-first over the table)."""
    seen, frontier = {status}, [status]
    while frontier:
        following = [after for (state, _event), after in TRANSITIONS.items() if state in frontier]
        frontier = [after for after in following if after not in seen]
        seen.update(frontier)
    return target in seen
