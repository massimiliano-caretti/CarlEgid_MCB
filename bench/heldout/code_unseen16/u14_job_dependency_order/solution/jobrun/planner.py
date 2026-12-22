from __future__ import annotations

from jobrun.config import ConfigError, Job


class CycleError(ConfigError):
    pass


def _find_cycle(jobs: dict[str, Job], names: list[str]) -> list[str]:
    """A cycle among `names` (jobs that could never become ready), as a list of names ending where it started."""
    remaining = set(names)
    for start in names:
        path, seen = [start], {start: 0}
        current = start
        while True:
            following = next((need for need in jobs[current].needs if need in remaining), None)
            if following is None:
                break
            if following in seen:
                return path[seen[following]:] + [following]
            seen[following] = len(path)
            path.append(following)
            current = following
    return names


def _with_needs(jobs: dict[str, Job], only: list[str]) -> set[str]:
    selected: set[str] = set()
    stack = list(only)
    while stack:
        name = stack.pop()
        if name not in jobs:
            raise ConfigError(f"unknown job {name!r}")
        if name not in selected:
            selected.add(name)
            stack.extend(jobs[name].needs)
    return selected


def plan(jobs: dict[str, Job], only: list[str] | None = None) -> list[str]:
    """The names of the jobs to run, in the order to run them: every job after the jobs it needs, ready jobs in
    file order."""
    selected = _with_needs(jobs, only) if only else set(jobs)
    pending = [name for name in jobs if name in selected]
    order: list[str] = []
    done: set[str] = set()
    while pending:
        ready = next((name for name in pending if all(need in done for need in jobs[name].needs)), None)
        if ready is None:
            cycle = _find_cycle(jobs, pending)
            raise CycleError("dependency cycle: " + " -> ".join(cycle))
        order.append(ready)
        done.add(ready)
        pending.remove(ready)
    return order
