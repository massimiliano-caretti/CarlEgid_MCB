"""
The runs a merge takes and the order it takes them in.

A run is the finished work of one isolated copy of the project (an isolated delegation, a team task, an arena's
picked attempt: engine/coding/strategies/arena.py records, data/arenas/<id>.json) as its file changes: for each file
the content it started from (its hash), the content it ended with.

Order: the user's when given (only those runs, in that order); otherwise the runs that share no file with another
first, then the ones that do, fewer shared files first, smaller first (diff lines), oldest first. Each clean merge
then leaves less for the conflicting ones to disagree with.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from engine.coding.workspace.worktrees import FileChange

MERGEABLE_KINDS = ("delegate", "team", "arena")
PROJECT_AGENT = "project"            # a project's own integrated patch (engine/agents/projects/integration.py)


@dataclass
class MergeRun:
    id: str
    task: str
    changes: list[FileChange]
    attempt: int = 1
    size: int = 0                    # diff lines
    created_at: str = ""
    extra: dict[str, Any] = field(default_factory=dict)

    @property
    def paths(self) -> set[str]:
        return {change.path for change in self.changes}


def picked_attempt(record: Any) -> Any:
    """The attempt a record offers for a merge (None: none): the only attempt that changed files, or an arena's
    validated automatic pick. An arena without a pick holds alternatives, not work to combine."""
    with_changes = [attempt for attempt in record.attempts if attempt.changes]
    if record.kind != "arena" and len(with_changes) == 1:
        return with_changes[0]
    if record.kind == "arena" and record.auto_pick:
        return next((attempt for attempt in with_changes if attempt.number == record.auto_pick), None)
    return None


def mergeable(record: Any, project_root: str) -> bool:
    from engine.coding.strategies.arena import STATUS_READY

    return (record.kind in MERGEABLE_KINDS and record.agent != PROJECT_AGENT and record.status == STATUS_READY
            and record.project_root == project_root and picked_attempt(record) is not None)


def ready_records(store: Any, conversation_id: str, project_root: str) -> list[Any]:
    """The chat's records ready to merge into `project_root`, oldest first."""
    found = [record for record in store.for_conversation(conversation_id) if mergeable(record, project_root)]
    return sorted(found, key=lambda record: record.created_at)


def run_of(record: Any) -> MergeRun:
    attempt = picked_attempt(record)
    return MergeRun(record.id, record.task, attempt.file_changes(), attempt.number, attempt.diff_lines,
                    record.created_at)


def plan_order(runs: list[MergeRun], chosen: list[str] | None = None) -> list[MergeRun]:
    """The runs in merge order (module docstring); `chosen`: the user's ids, only those, in that order."""
    if chosen:
        by_id = {run.id: run for run in runs}
        return [by_id[run_id] for run_id in dict.fromkeys(chosen) if run_id in by_id]

    def shared(run: MergeRun) -> int:
        return sum(len(run.paths & other.paths) for other in runs if other is not run)

    position = {run.id: index for index, run in enumerate(runs)}
    return sorted(runs, key=lambda run: (shared(run) > 0, shared(run), run.size, run.created_at, position[run.id]))
