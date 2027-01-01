"""The order the database migrations run in."""

import heapq


class CycleError(ValueError):
    """The migrations' dependencies form a cycle."""


def _cycle(migrations: dict[str, list[str]], left: set[str]) -> list[str]:
    """One cycle among the migrations that could not be ordered (each of them waits on another one of them)."""
    start = min(left)
    path, seen = [start], {start: 0}
    while True:
        following = min(dep for dep in migrations[path[-1]] if dep in left)
        if following in seen:
            return path[seen[following]:]
        seen[following] = len(path)
        path.append(following)


def plan(migrations: dict[str, list[str]]) -> list[str]:
    """migrations: {name: [names of the migrations it depends on]}. Returns the names in an order where every
    migration comes after its dependencies, the alphabetically first among those ready (Kahn's algorithm with a
    heap). CycleError names one cycle; KeyError names an unknown dependency."""
    users: dict[str, list[str]] = {name: [] for name in migrations}
    waiting: dict[str, int] = {}
    for name, deps in migrations.items():
        distinct = set(deps)
        for dep in distinct:
            if dep not in migrations:
                raise KeyError(dep)
            users[dep].append(name)
        waiting[name] = len(distinct)
    ready = [name for name, count in waiting.items() if count == 0]
    heapq.heapify(ready)
    order = []
    while ready:
        name = heapq.heappop(ready)
        order.append(name)
        for user in users[name]:
            waiting[user] -= 1
            if waiting[user] == 0:
                heapq.heappush(ready, user)
    if len(order) < len(migrations):
        cycle = _cycle(migrations, set(migrations) - set(order))
        raise CycleError("dependency cycle: " + " -> ".join(cycle + cycle[:1]))
    return order
