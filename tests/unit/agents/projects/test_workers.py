"""
PC-7.1 / PC-7.2: the real executor of a project's tasks (engine/agents/projects/workers.py) with the sub-agent
replaced by a fake: the task works in its own worktree holding the changes of the tasks it waits for, the user's
folder is never touched, its tools never exceed the project's ceiling, a read-only project runs in plan mode, the
model work holds the generation gate, and the tokens come from the sub-agents' own records.
"""

from __future__ import annotations

import asyncio
import json

import pytest

from engine.agents.delegation.outcome import SpecialistOutcome
from engine.agents.projects import actions, integration, workers
from engine.agents.projects.concurrency import Gate
from engine.agents.projects.coordinator import Coordinator
from engine.agents.projects.handoff import RESULT_FENCE, Budget
from engine.agents.projects.model import DONE
from engine.agents.projects.roles import Assignment, TaskRun
from engine.agents.projects.store import ProjectStore
from engine.agents.runs import agent_runs
from engine.core.stream_events import StreamEvent

DONE_BLOCK = "```" + RESULT_FENCE + "\n" + json.dumps(
    {"status": "done", "summary": "ok", "evidence": [{"kind": "command", "text": "edited"}]}) + "\n```"


@pytest.fixture()
def project_of(services, tmp_path, monkeypatch):
    folder = tmp_path / "code"
    folder.mkdir()
    (folder / "app.py").write_text("x = 1\n")
    seen: list[dict] = []

    async def fake_outcome(agent, task, context, isolation=None, accept=False):
        root = isolation.project_root if isolation is not None else None
        seen.append({"agent": agent, "root": root, "tools": context.allowed_tools, "plan_mode": context.plan_mode,
                     "files": sorted(p.name for p in root.iterdir()) if root else [], "task": task})
        if root is not None and "Write b" in task:
            (root / "b.py").write_text((root / "a.py").read_text() + "b = 2\n")
        elif root is not None and "Write a" in task:
            (root / "a.py").write_text("a = 1\n")
        registry = agent_runs.current()
        run_id = registry.start(agent, "specialist", task)
        registry.record(run_id)["tokens"] = 77
        registry.end(run_id)
        return SpecialistOutcome(agent, DONE_BLOCK, run_id="r1")

    async def no_wait(services, model_name, run_id=""):
        return 0.0

    monkeypatch.setattr("engine.agents.specialists.specialist_runner.run_specialist_outcome", fake_outcome)
    monkeypatch.setattr("engine.agents.delegation.background.wait_for_model", no_wait)

    def make(plan, permissions=None):
        project = actions.create(services, None, {"goal": "Add b", "folder": str(folder), "plan": plan,
                                                  "permissions": permissions or {}})
        return project, folder, seen
    return make


def test_tasks_work_in_worktrees_holding_the_earlier_changes_and_never_touch_the_folder(services, project_of):
    project, folder, seen = project_of([
        {"id": "a", "title": "Write a", "role": "implementer", "files": ["a.py"]},
        {"id": "b", "title": "Write b", "role": "implementer", "needs": ["a"], "files": ["b.py"],
         "tools": ["read_file", "write_file", "run_shell"]}], permissions={"tools": ["read_*", "write_*"]})
    executor = workers.executor_for(services, project)
    store = ProjectStore(services.database)

    async def go():
        coordinator = Coordinator(store, project.id, executor, known=lambda name: False,
                                  changes=lambda p, t, c: integration.save_changes(services, p, t, c),
                                  integrate=lambda p, ts: integration.prepare(services, p, ts,
                                                                              {"b": ["a"], "a": []}))
        return await coordinator.run()
    finished = asyncio.run(go())
    assert [task.status for task in store.tasks(project.id)] == [DONE, DONE]
    assert seen[0]["agent"] == "coder" and seen[0]["root"] != folder and "a.py" not in seen[0]["files"]
    assert "a.py" in seen[1]["files"], "the dependent task did not get the earlier task's change"
    assert seen[1]["tools"] == ("read_file", "write_file"), "a tool above the project's ceiling was allowed"
    assert "handoff-result" in seen[1]["task"] and "Isolated working copy" in seen[1]["task"]
    assert sorted(p.name for p in folder.iterdir()) == ["app.py"], "the user's folder was changed"
    assert finished.integration["status"] == "ready"
    assert {item["path"] for item in finished.integration["files"]} == {"a.py", "b.py"}
    assert finished.spent.tokens == 154


def test_a_read_only_project_runs_in_plan_mode_without_a_worktree(services, project_of):
    project, folder, seen = project_of([{"id": "p", "title": "Map the code", "role": "planner"}],
                                       permissions={"mode": "read_only"})
    executor = workers.executor_for(services, project)
    task = ProjectStore(services.database).task(project.id, "p")
    gate = Gate()
    run = TaskRun(project, task, Assignment("planner", "explorer", "explorer"), gate, Budget())
    execution = asyncio.run(executor(type("Brief", (), {"render": lambda self: "Map the code"})(), run))
    assert seen[0]["plan_mode"] is True and seen[0]["root"] is None and execution.ok
    assert execution.changes == [] and gate.most == 1


def test_the_token_meter_counts_ended_sub_agents_only():
    meter = workers.TokenMeter()
    meter(StreamEvent("agents", {"agents": [{"tokens": 5}]}))
    meter(StreamEvent("agents", {"done": [{"tokens": 30}, {"tokens": 12}]}))
    assert meter.tokens == 42


def test_conflicting_changes_are_never_combined(services, project_of):
    project, _, _ = project_of([{"id": "a", "title": "A", "role": "implementer", "files": ["a.py"]},
                                {"id": "b", "title": "B", "role": "implementer", "files": ["src/"]}])
    from engine.coding.workspace.worktrees import FileChange

    store = ProjectStore(services.database)
    tasks = store.tasks(project.id)
    integration.save_changes(services, project, tasks[0], [FileChange("a.py", None, "a\n", "")])
    integration.save_changes(services, project, tasks[1], [FileChange("a.py", None, "b\n", "")])
    for task in tasks:
        task.status = DONE
    state = integration.prepare(services, project, tasks, {"a": [], "b": []})
    assert state["status"] == "conflict" and len(state["conflicts"]) == 2
    with pytest.raises(Exception):
        integration.apply(services, project)


def test_a_callable_role_runs_through_its_own_contract(services, project_of):
    """PC-7.3 role in a project: run_role builds its message (brief + facts), and its checked result is what the
    coordinator stores (the planner's DONE_BLOCK has no plan artefact, so the contract does not keep a bare done)."""
    project, folder, seen = project_of([{"id": "p", "title": "Plan the change", "role": "planner"}])
    executor = workers.executor_for(services, project)
    store = ProjectStore(services.database)

    async def go():
        coordinator = Coordinator(store, project.id, executor, known=lambda name: name == "planner",
                                  changes=lambda p, t, c: integration.save_changes(services, p, t, c),
                                  integrate=lambda p, ts: integration.prepare(services, p, ts, {"p": []}))
        return await coordinator.run()
    asyncio.run(go())
    assert seen and seen[0]["agent"] == "planner" and "role: planner" in seen[0]["task"]
    task = store.tasks(project.id)[0]
    assert task.status == "blocked" and task.result["status"] == "unclear"
    assert any("no plan artefact" in b for b in task.result["blockers"])
