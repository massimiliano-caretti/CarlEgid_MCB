"""
A project's plan: the tasks and their dependencies, given by the user or written by a planner role, validated before
anything runs; the readiness of each task; and the replan of ONE blocked branch.

A plan is a list of tasks (JSON, or YAML from the CLI):

    [{"id": "t1", "title": "Find the parser's callers", "role": "planner"},
     {"id": "t2", "title": "Fix the parser", "role": "implementer", "needs": ["t1"], "files": ["src/parser/"],
      "success": ["tests/test_parser.py passes"], "budget": {"seconds": 900, "attempts": 2}},
     {"id": "t3", "title": "Test it", "role": "tester", "needs": ["t2"]}]

The ids follow the workflow engine's step ids and the order is checked by the same code (workflows/definition.py:
an unknown dependency or a cycle refuses the whole plan with every problem). A planner role answers with the same
list in a ```project-plan``` block (or as "tasks" in its handoff-result block).

The blocked branch is the blocked task and every task that depends on it, directly or not, and is not done: a replan
replaces only those; the rest of the project keeps its state and its results.
"""

from __future__ import annotations

import json
import re
from typing import Any

from engine.agents.projects.handoff import RESULT_FENCE
from engine.agents.projects.model import (BLOCKED, DONE, FAILED, READ_ONLY, READY, RUNNING, STOPPED, WAITING, Task,
                                          budget_of)
from engine.agents.workflows import definition

PLAN_FENCE = "project-plan"
MAX_TASKS = definition.MAX_STEPS
MAX_TITLE = 200
MAX_GOAL = 4000
ROLE = re.compile(r"[a-z][a-z0-9_-]{0,39}")
_PLAN_BLOCK = re.compile(r"```" + PLAN_FENCE + r"\s*\n(.*?)\n```", re.S)
_RESULT_BLOCK = re.compile(r"```" + RESULT_FENCE + r"\s*\n(.*?)\n```", re.S)
# Roles that only read: their tasks never act outside their worktree, so a crash or a stop may run them again
READ_ONLY_ROLES = frozenset({"planner", "architect", "explorer", "reviewer", "release_reviewer", "release-reviewer",
                             "performance_analyst", "performance-analyst", "researcher"})
PLANNER_GOAL = (
    "Split this request into tasks for a team of roles and answer with the plan in a ```" + PLAN_FENCE + "``` block "
    "holding a JSON list: [{\"id\": \"t1\", \"title\": \"...\", \"role\": \"planner|implementer|tester|reviewer|"
    "bug_reproducer|...\", \"needs\": [ids it waits for], \"files\": [paths or folders it may change], "
    "\"success\": [checkable criteria], \"budget\": {\"seconds\": 900, \"attempts\": 1}}]. Ids: lower-case letters, "
    "digits, - or _. Give every writing task its own files; keep the plan short (a single task is fine for a small "
    "request).\n\nRequest: {goal}")
REPLAN_GOAL = (
    "Task {task} ({title}) is blocked: {blockers}. Replace ONLY this branch (the task and the ones that waited for it: "
    "{branch}) with new tasks, in a ```" + PLAN_FENCE + "``` block (same JSON list as a plan; new ids, not used by "
    "{taken}). A new task may need the done tasks {done}. Project goal: {goal}")


def fill(template: str, **values: object) -> str:
    """The template with its {name} places filled (the JSON braces of the templates stay as they are)."""
    for name, value in values.items():
        template = template.replace("{" + name + "}", str(value))
    return template


class PlanError(ValueError):
    def __init__(self, problems: list[str]):
        super().__init__("; ".join(problems))
        self.problems = list(problems)


def _strings(value: Any, limit: int = 40) -> list[str]:
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list):
        return []
    return [str(item).strip()[:300] for item in value if str(item).strip()][:limit]


def _items(raw: Any) -> list:
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            raise PlanError(["the plan is not JSON"]) from None
    if isinstance(raw, dict):
        raw = raw.get("tasks") if "tasks" in raw else raw.get("plan")
    if not isinstance(raw, list) or not raw:
        raise PlanError(["a plan is a non-empty list of tasks"])
    if len(raw) > MAX_TASKS:
        raise PlanError([f"at most {MAX_TASKS} tasks"])
    return raw


def parse_plan(raw: Any, *, taken: set[str] | frozenset[str] = frozenset(), first_seq: int = 1,
               known_ids: set[str] | frozenset[str] = frozenset(), mode: str = "", has_folder: bool = True
               ) -> list[Task]:
    """The plan's tasks (status waiting, seq from first_seq), or PlanError with every problem. taken: ids already
    used in the project (a replan); known_ids: tasks outside the plan a new task may need."""
    problems: list[str] = []
    tasks: list[Task] = []
    for index, item in enumerate(_items(raw)):
        where = f"task {index + 1}"
        if not isinstance(item, dict):
            problems.append(f"{where}: an object with title and role")
            continue
        task_id = str(item.get("id") or f"t{first_seq + index}").strip().lower()
        if not definition.STEP_ID.fullmatch(task_id):
            problems.append(f"{where}: id {task_id!r}: lower-case letters, digits, - or _, starting with a letter")
        if task_id in taken:
            problems.append(f"{where}: id {task_id} is already a task of the project")
        role = str(item.get("role") or "").strip().lower().replace(" ", "_")
        if not ROLE.fullmatch(role):
            problems.append(f"{where}: role {role!r}: a role name such as implementer, tester or reviewer")
        title = " ".join(str(item.get("title") or item.get("goal") or "").split())[:MAX_TITLE]
        if not title:
            problems.append(f"{where}: a title")
        side = item.get("side_effects")
        side_effects = bool(side) if side is not None else (role not in READ_ONLY_ROLES and not has_folder)
        if mode == READ_ONLY and role not in READ_ONLY_ROLES:
            problems.append(f"{where}: role {role} may write, and the project is read-only")
        tasks.append(Task(project_id="", id=task_id, seq=first_seq + index, title=title, role=role,
                          goal=str(item.get("goal") or "").strip()[:MAX_GOAL],
                          depends=[need.lower() for need in _strings(item.get("needs") or item.get("depends"))],
                          files=_strings(item.get("files"), 60), tools=_strings(item.get("tools"), 60),
                          budget=budget_of(item.get("budget")), success=_strings(item.get("success"), 20),
                          side_effects=side_effects))
    problems += _order_problems(tasks, set(known_ids))
    if problems:
        raise PlanError(problems)
    return tasks


def _order_problems(tasks: list[Task], outside: set[str]) -> list[str]:
    """Duplicate ids, unknown dependencies and cycles, found by the workflow engine's own validation."""
    ids = [task.id for task in tasks]
    problems = [f"id {task_id} is used twice" for task_id in sorted({i for i in ids if ids.count(i) > 1})]
    steps = [{"id": task.id, "agent": task.role or "x", "task": "-",
              "needs": [need for need in task.depends if need not in outside]} for task in tasks]
    if problems or not steps:
        return problems
    try:
        definition.build({"name": "project-plan", "steps": steps}, "project-plan")
    except definition.WorkflowError as exc:
        problems += [problem.replace("step ", "task ").replace("steps ", "tasks ") for problem in exc.problems]
    return problems


def plan_from_text(text: str) -> list | None:
    """The plan a planner wrote: its last ```project-plan``` block, else "tasks" / "plan" of its result block."""
    for pattern in (_PLAN_BLOCK, _RESULT_BLOCK):
        for block in reversed(pattern.findall(text or "")):
            try:
                value = json.loads(block)
            except ValueError:
                continue
            if isinstance(value, dict):
                value = value.get("tasks") or value.get("plan")
            if isinstance(value, list) and value:
                return value
    return None


# --------------------------------------------------------------------------- #
# Readiness and branches
# --------------------------------------------------------------------------- #

def refresh(tasks: list[Task]) -> list[Task]:
    """waiting <-> ready from the dependencies' state; the tasks whose status changed are returned."""
    done = {task.id for task in tasks if task.status == DONE}
    changed = []
    for task in tasks:
        ready = all(need in done for need in task.depends)
        if task.status == WAITING and ready:
            task.status = READY
            changed.append(task)
        elif task.status == READY and not ready:
            task.status = WAITING
            changed.append(task)
    return changed


def dependents(tasks: list[Task], task_id: str) -> list[str]:
    """Every task that waits for task_id, directly or not (in plan order)."""
    found: set[str] = {task_id}
    grew = True
    while grew:
        grew = False
        for task in tasks:
            if task.id not in found and any(need in found for need in task.depends):
                found.add(task.id)
                grew = True
    return [task.id for task in tasks if task.id in found and task.id != task_id]


def ancestors(tasks: list[Task], task_id: str) -> list[str]:
    """Every task task_id waits for, directly or not (in plan order)."""
    by_id = {task.id: task for task in tasks}
    found: set[str] = set()
    pending = list(by_id[task_id].depends) if task_id in by_id else []
    while pending:
        need = pending.pop()
        if need in by_id and need not in found:
            found.add(need)
            pending += by_id[need].depends
    return [task.id for task in tasks if task.id in found]


def branch(tasks: list[Task], task_id: str) -> list[str]:
    """The blocked branch: the task and its dependents that are not done."""
    status = {task.id: task.status for task in tasks}
    return [task_id] + [tid for tid in dependents(tasks, task_id) if status.get(tid) != DONE]


def replace_branch(tasks: list[Task], task_id: str, raw_plan: Any, mode: str = "", has_folder: bool = True
                   ) -> tuple[list[str], list[Task], list[Task]]:
    """(removed ids, changed tasks, new tasks) of a replan of task_id's branch; PlanError when the new plan is not
    valid or the branch is running. A new task without dependencies waits for what the blocked task waited for; a
    kept task that waited for a removed one waits for the new plan's last tasks instead."""
    removed = branch(tasks, task_id)
    by_id = {task.id: task for task in tasks}
    if any(by_id[tid].status == RUNNING for tid in removed):
        raise PlanError([f"a task of the branch of {task_id} is running: stop it first"])
    kept = [task for task in tasks if task.id not in removed]
    first = max([task.seq for task in tasks] or [0]) + 1
    added = parse_plan(raw_plan, taken={task.id for task in kept}, first_seq=first,
                       known_ids={task.id for task in kept}, mode=mode, has_folder=has_folder)
    roots = by_id[task_id].depends if task_id in by_id else []
    for task in added:
        if not task.depends:
            task.depends = [need for need in roots if need not in removed]
    needed = {need for task in added for need in task.depends}
    leaves = [task.id for task in added if task.id not in needed] or [added[-1].id]
    changed = []
    for task in kept:
        if any(need in removed for need in task.depends):
            task.depends = [need for need in task.depends if need not in removed] + leaves
            changed.append(task)
    problems = _order_problems(kept + added, set())
    if problems:
        raise PlanError(problems)
    return removed, changed, added


def reopenable(task: Task) -> bool:
    return task.status in (BLOCKED, FAILED, STOPPED)
