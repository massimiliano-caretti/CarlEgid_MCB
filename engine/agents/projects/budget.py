"""
One shared budget per project (PC-7.4): seconds of work, tokens of the roles' model calls, attempts of the roles.
0 = no limit of that kind. Seconds are WORKING seconds: the time a task waits for the model (the generation gate, a
background slot, a chat turn holding the model) is measured apart (Spent.waiting, usage.py) and never charged.
Every task's work is charged to the task and to the project as it happens.

A task starts with its SHARE: its own budget, never above what the project has left (a kind the task does not limit
takes what is left). When the share is spent the task stops cleanly (status stopped, a note "budget: ..."), and when
the project's budget of any kind is spent no further task starts: the project stops and says which kind ran out.
"""

from __future__ import annotations

from engine.agents.projects.handoff import Budget
from engine.agents.projects.model import Project, Task

KINDS = ("seconds", "tokens", "attempts")


class BudgetSpent(Exception):
    """A task's share (or the project's budget) is spent: str(exc) says which."""


def left(project: Project) -> dict[str, float | None]:
    """What the project has left of each kind (None = no limit)."""
    limits = {"seconds": project.budget.seconds, "tokens": project.budget.tokens, "attempts": project.budget.attempts}
    spent = {"seconds": project.spent.seconds, "tokens": project.spent.tokens, "attempts": project.spent.attempts}
    return {kind: (max(0, limits[kind] - spent[kind]) if limits[kind] else None) for kind in KINDS}


def spent_kinds(project: Project) -> list[str]:
    """The kinds of the project's budget that are spent ([] = it may go on)."""
    return [kind for kind, value in left(project).items() if value is not None and value <= 0]


def share(project: Project, task: Task) -> Budget:
    """The task's share: its own limits within what the project has left (0 = no limit)."""
    remaining = left(project)

    def bounded(own: int, kind: str, default: int = 0) -> int:
        rest = remaining[kind]
        own = own or default
        if rest is None:
            return own
        rest = max(1, int(rest)) if kind == "attempts" else int(rest)
        return min(own, rest) if own else rest

    return Budget(seconds=bounded(task.budget.seconds, "seconds"), tokens=bounded(task.budget.tokens, "tokens"),
                  attempts=max(1, bounded(task.budget.attempts, "attempts", 1)))


def check(task: Task, limit: Budget, started_attempts: int) -> None:
    """BudgetSpent when the task may not start another attempt within its share."""
    if limit.tokens and task.spent.tokens >= limit.tokens:
        raise BudgetSpent(f"{task.spent.tokens} of {limit.tokens} tokens used")
    if limit.attempts and started_attempts >= limit.attempts:
        raise BudgetSpent(f"{started_attempts} of {limit.attempts} attempt(s) used")


def charge(project: Project, task: Task, seconds: float = 0.0, tokens: int = 0, attempts: int = 0,
           waiting: float = 0.0) -> None:
    """seconds: working seconds only; waiting: the seconds it waited for the model (kept apart, never a limit)."""
    task.spent.add(seconds, tokens, attempts, waiting)
    project.spent.add(seconds, tokens, attempts, waiting)


def view(project: Project) -> dict:
    """{kind: {"limit", "used", "left"}} for the board (limit 0 = none)."""
    remaining = left(project)
    limits = {"seconds": project.budget.seconds, "tokens": project.budget.tokens, "attempts": project.budget.attempts}
    used = {"seconds": project.spent.seconds, "tokens": project.spent.tokens, "attempts": project.spent.attempts}
    return {kind: {"limit": limits[kind], "used": used[kind], "left": remaining[kind]} for kind in KINDS}
