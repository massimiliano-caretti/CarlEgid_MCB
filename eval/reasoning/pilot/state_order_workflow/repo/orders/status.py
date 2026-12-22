"""An order's status (docs/workflow.md)."""


class InvalidTransition(Exception):
    """The event is not allowed in the order's current status."""


def advance(status: str, event: str) -> str:
    """The order's status after the event."""
    if event == "pay":
        return "paid"
    if event == "ship":
        return "shipped"
    if event == "deliver":
        return "delivered"
    if event == "lose":
        return "lost"
    if event == "return":
        return "returned"
    if event == "cancel":
        return "cancelled" if status == "new" else "refunded"
    if event == "refund":
        return "refunded"
    raise InvalidTransition(f"unknown event {event!r}")
