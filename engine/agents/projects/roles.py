"""
Which agent does a task's role, and what the coordinator hands to the work and gets back.

A role is picked BY NAME from the registry the "@" menu and list_agents use (the built-in specialists of
engine/agents/specialists, the domain agents, the custom agents: delegation.kind_known). A role the registry does
not have falls back on the coding team's roles (engine/agents/specialists/team_mode.py):

  explorer     planner, architect, explorer, researcher...: the read-only explorer (a plan, a map of the code)
  implementer  implementer, bug_reproducer, patch_integrator, frontend_qa...: the coder in an isolated worktree
  tester       tester: the coder writes and runs the tests in a worktree holding the earlier tasks' changes; the
               project's tests are then run there by the engine (evidence it measured, never the model's word)
  reviewer     reviewer, release_reviewer, performance_analyst: the independent reviewer of the team, over the diff
               of the earlier tasks (its findings checked deterministically)

The work itself is injected (Executor): workers.py runs the real sub-agents; the tests run fakes.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

from engine.agents.projects.concurrency import Gate
from engine.agents.projects.handoff import Budget, Evidence, TaskBrief
from engine.agents.projects.model import Project, Task

EXPLORER, IMPLEMENTER, TESTER, REVIEWER = "explorer", "implementer", "tester", "reviewer"
TEAM_ROLES = (EXPLORER, IMPLEMENTER, TESTER, REVIEWER)
FALLBACK = {
    "planner": EXPLORER, "architect": EXPLORER, "explorer": EXPLORER, "researcher": EXPLORER,
    "tester": TESTER, "test": TESTER,
    "reviewer": REVIEWER, "release_reviewer": REVIEWER, "release-reviewer": REVIEWER,
    "performance_analyst": REVIEWER, "performance-analyst": REVIEWER,
}
PLANNER = "planner"


@dataclass
class Assignment:
    role: str                     # the task's role as planned
    agent: str                    # the agent that runs: the registry's own, or the team role's machinery
    team_role: str = ""           # "" = a registry agent; else explorer | implementer | tester | reviewer


def assign(role: str, known: Callable[[str], bool]) -> Assignment:
    """The registry's agent of that name, else the team role it falls back on."""
    name = str(role or "").strip()
    try:
        found = bool(name) and bool(known(name))
    except Exception:                        # a registry that cannot answer: the team's roles still work
        found = False
    if found:
        return Assignment(name, name)
    team = FALLBACK.get(name, IMPLEMENTER)
    return Assignment(name, {EXPLORER: "explorer", REVIEWER: "reviewer"}.get(team, "coder"), team)


@dataclass
class TaskRun:
    """What the work of one attempt gets besides the brief."""
    project: Project
    task: Task
    assignment: Assignment
    gate: Gate
    share: Budget
    attempt: int = 1
    earlier: list[Task] = field(default_factory=list)       # the tasks this one waits for, directly or not
    run_id: str = ""


@dataclass
class Execution:
    """The outcome of one attempt."""
    text: str = ""                # the role's answer: its handoff-result block is read by RoleResult.from_text
    ok: bool = True               # False: the run itself could not complete (error)
    error: str = ""
    run_id: str = ""
    seconds: float = 0.0
    tokens: int = 0
    steps: int = 0
    tool_calls: int = 0
    changes: list[Any] = field(default_factory=list)       # FileChange of an isolated run
    skipped: list[str] = field(default_factory=list)       # changed files that cannot be carried (binary, too large)
    given: str = ""               # the identity (checks.patch_id) of the earlier work a reviewer read
    isolated: bool = False        # it ran in its own worktree: `changes` is then the whole of what it changed
    evidence: list[Evidence] = field(default_factory=list)  # measured by the engine (tests run), added to the role's


Executor = Callable[[TaskBrief, TaskRun], Awaitable[Execution]]

# Roles whose work IS a change of files: "done" with an empty diff in their worktree is not done (PC-7 2026-12-12)
WRITING_ROLES = frozenset({"implementer", "coder", "developer", "fixer", "bug_reproducer", "bug-reproducer"})
EMPTY_DIFF_NOTE = "it said done but changed no file in its worktree (empty diff): read its answer, then reopen or replan it"


def empty_done(role: str, execution: Execution) -> bool:
    """A writing role's "done" from its own worktree with no change at all."""
    return execution.isolated and not execution.changes and str(role or "").strip().lower() in WRITING_ROLES
