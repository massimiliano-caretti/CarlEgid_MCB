"""The support tickets' flow."""

TRANSITIONS: dict[tuple[str, str], str] = {
    ("new", "assign"): "assigned", ("new", "close"): "closed", ("new", "escalate"): "escalated",
    ("assigned", "start"): "in_progress", ("assigned", "escalate"): "escalated",
    ("in_progress", "ask"): "waiting_customer", ("in_progress", "fix"): "resolved",
    ("in_progress", "escalate"): "escalated",
    ("waiting_customer", "reply"): "in_progress", ("waiting_customer", "timeout"): "closed",
    ("escalated", "assign"): "assigned", ("escalated", "fix"): "resolved",
    ("resolved", "confirm"): "closed", ("resolved", "reopen"): "in_progress",
    ("closed", "reopen"): "assigned",
}


def events_to(start: str, goal: str, avoid: tuple[str, ...] = (), transitions=None) -> list[str] | None:
    """A list of events that takes a ticket from start to goal (transitions: the flow, TRANSITIONS by default)."""
    flow = TRANSITIONS if transitions is None else transitions
    seen: set[str] = set()

    def search(state: str) -> list[str] | None:
        if state == goal:
            return []
        seen.add(state)
        for (source, event), target in flow.items():
            if source == state and target not in seen:
                rest = search(target)
                if rest is not None:
                    return [event, *rest]
        return None
    return search(start)
