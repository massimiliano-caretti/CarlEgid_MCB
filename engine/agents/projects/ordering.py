"""
Same-file work put in order before it runs: two writing tasks whose declared files overlap (the rules of
engine/coding/workspace/file_ownership.py) and that do not wait for each other would each change the same files
without seeing the other's work, and their changes could only be a conflict in the integrated patch. The plan avoids
it: the later task in plan order waits for the earlier one, so it starts in a worktree that already holds the earlier
task's changes. Every such dependency goes to the decisions log with the files that made it.

  order_overlaps(tasks)    adds the dependencies in place; [(later, earlier, shared files)] for the log
  record(store, ...)       writes them to the project's decisions log (who: "coordinator", kind: "order")

Only tasks that have not started get a new dependency (a running or finished task keeps its own); read-only roles and
tasks without declared files are left alone (an undeclared change is caught later, and "Rebase and retry" fixes it).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from engine.agents.projects.model import READY, WAITING, Task
from engine.agents.projects.plan import READ_ONLY_ROLES
from engine.coding.workspace.file_ownership import overlap

if TYPE_CHECKING:
    from engine.agents.projects.store import ProjectStore

Ordered = tuple[str, str, list[str]]
SHOWN_FILES = 4


def _writes(task: Task) -> bool:
    return bool(task.files) and task.role not in READ_ONLY_ROLES


def _ancestors(by_id: dict[str, Task], task_id: str) -> set[str]:
    found: set[str] = set()
    pending = list(by_id[task_id].depends) if task_id in by_id else []
    while pending:
        need = pending.pop()
        if need in by_id and need not in found:
            found.add(need)
            pending += by_id[need].depends
    return found


def order_overlaps(tasks: list[Task]) -> list[Ordered]:
    """Makes every later writing task wait for an earlier one (plan order) that may change the same files and that
    neither task waits for; never a cycle (an edge is added only when neither already waits for the other)."""
    ordered: list[Ordered] = []
    by_id = {task.id: task for task in tasks}
    writers = sorted((task for task in tasks if _writes(task)), key=lambda task: task.seq)
    for index, later in enumerate(writers):
        if later.status not in (WAITING, READY):
            continue
        for earlier in writers[:index]:
            shared = overlap(earlier.files, later.files)
            if not shared:
                continue
            if earlier.id in _ancestors(by_id, later.id) or later.id in _ancestors(by_id, earlier.id):
                continue
            later.depends = [*later.depends, earlier.id]
            ordered.append((later.id, earlier.id, shared))
    return ordered


def changed_tasks(tasks: list[Task], ordered: list[Ordered]) -> list[Task]:
    """The tasks of `tasks` that got a dependency (to be saved)."""
    names = {later for later, _, _ in ordered}
    return [task for task in tasks if task.id in names]


def merged(first: list[Task], second: list[Task]) -> list[Task]:
    """Both lists, each task once (the same object is saved once)."""
    return list({task.id: task for task in [*first, *second]}.values())


def record(store: "ProjectStore", project_id: str, ordered: list[Ordered]) -> None:
    for later, earlier, shared in ordered:
        files = ", ".join(shared[:SHOWN_FILES]) + (f" (+{len(shared) - SHOWN_FILES})" if len(shared) > SHOWN_FILES
                                                   else "")
        store.log(project_id, "coordinator", "order", f"{later} waits for {earlier}",
                  why=f"both may change {files}: the later task in plan order works on top of the earlier one's "
                      "changes, so they never conflict", task_id=later)
