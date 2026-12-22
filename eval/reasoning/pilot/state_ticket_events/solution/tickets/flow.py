"""The support tickets' flow."""

from collections import deque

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
    """The shortest list of events from start to goal that never enters a state of avoid (start is allowed), the
    alphabetically smallest among the shortest; None when there is none. Breadth-first search, events tried in
    alphabetical order: the first time a state is reached is by its smallest shortest list."""
    flow = TRANSITIONS if transitions is None else transitions
    if start == goal:
        return []
    moves: dict[str, list[tuple[str, str]]] = {}
    for (source, event), target in flow.items():
        moves.setdefault(source, []).append((event, target))
    for options in moves.values():
        options.sort()
    blocked = set(avoid)
    previous: dict[str, tuple[str, str]] = {}
    queue, seen = deque([start]), {start}
    while queue:
        state = queue.popleft()
        for event, target in moves.get(state, []):
            if target in seen or target in blocked:
                continue
            seen.add(target)
            previous[target] = (state, event)
            if target == goal:
                events = []
                while target != start:
                    target, event = previous[target]
                    events.append(event)
                return events[::-1]
            queue.append(target)
    return None
