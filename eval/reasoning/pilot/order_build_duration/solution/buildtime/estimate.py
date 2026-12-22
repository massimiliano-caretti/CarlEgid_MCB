"""How long the CI build takes."""

from collections import deque


def _finish_times(steps: dict[str, tuple[int, list[str]]]) -> tuple[dict[str, int], dict[str, str | None]]:
    """Each step's finish minute and the step it waited for last, filled in dependency order (no recursion)."""
    waiting = {name: len(set(needs)) for name, (_minutes, needs) in steps.items()}
    users: dict[str, list[str]] = {name: [] for name in steps}
    for name, (_minutes, needs) in steps.items():
        for need in set(needs):
            users[need].append(name)
    finish: dict[str, int] = {}
    last: dict[str, str | None] = {}
    queue = deque(sorted(name for name, count in waiting.items() if count == 0))
    while queue:
        name = queue.popleft()
        minutes, needs = steps[name]
        before = max(needs, key=lambda need: (finish[need], need), default=None)
        finish[name] = minutes + (finish[before] if before is not None else 0)
        last[name] = before
        for user in users[name]:
            waiting[user] -= 1
            if waiting[user] == 0:
                queue.append(user)
    return finish, last


def total_minutes(steps: dict[str, tuple[int, list[str]]]) -> int:
    """steps: {name: (minutes, [names of the steps it needs first])}. With as many workers as needed, every step
    starts when the steps it needs are done: the build's duration is the longest chain (a longest path in the DAG)."""
    finish, _last = _finish_times(steps)
    return max(finish.values(), default=0)


def critical_path(steps: dict[str, tuple[int, list[str]]]) -> list[str]:
    """One longest chain of steps, first to last: its minutes add up to total_minutes(steps)."""
    finish, last = _finish_times(steps)
    if not finish:
        return []
    name: str | None = max(finish, key=lambda step: (finish[step], step))
    path = []
    while name is not None:
        path.append(name)
        name = last[name]
    return path[::-1]
