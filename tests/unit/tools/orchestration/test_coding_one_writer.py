"""
I31: one writer per working tree in delegate_parallel.

Two scripted coders edit the same file of the open project: the first works in place, the second in an isolated copy
(its diff comes back with a card); without an open project the writers run one after another; explorers and
specialists that never write are untouched (engine/agents/delegation/writers.py; the agents that write files by running
code or write_file take turns: tests/unit/agents/delegation/test_parallel_writers.py).
"""

from __future__ import annotations

import asyncio
from pathlib import Path

from engine.tools.framework.base import ToolContext


def make_context(services, project_root=None):
    async def emit(event):
        return None

    conversation = services.conversations.create_conversation()
    if project_root:
        services.conversations.update_conversation(conversation["id"], code_folder=str(project_root))
    return ToolContext(conversation_id=conversation["id"], model_name="m", services=services, emit=emit,
                       project_root=project_root)


def make_project(root: Path) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "calc.py").write_text("def add(a, b):\n    return a - b\n")
    return root


def scripted_coders(monkeypatch, project: Path | None, workspace: Path | None = None):
    """Every specialist appends its task to calc.py; records the in-place writers running at the same time."""
    state = {"active": 0, "max_active": 0, "calls": []}

    async def run_specialist(agent, task, context, isolation=None):
        root = isolation.project_root if isolation else (project or workspace)
        state["calls"].append((agent, task.splitlines()[0] if isolation is None else "isolated", isolation is not None))
        if agent == "coder" and isolation is None:
            state["active"] += 1
            state["max_active"] = max(state["max_active"], state["active"])
        await asyncio.sleep(0.05)                       # long enough for a parallel writer to overlap
        if agent == "coder":
            target = root / "calc.py"
            target.write_text(target.read_text() + f"# {agent}: {task.splitlines()[0][:20]}\n")
        if agent == "coder" and isolation is None:
            state["active"] -= 1
        return f"{agent} done", []

    async def run_specialist_outcome(agent, task, context, isolation=None, accept=False):
        from engine.agents.delegation.outcome import SpecialistOutcome

        report, files = await run_specialist(agent, task, context, isolation)
        return SpecialistOutcome(agent, report, files)

    monkeypatch.setattr("engine.agents.specialists.specialist_runner.run_specialist", run_specialist)
    monkeypatch.setattr("engine.agents.specialists.specialist_runner.run_specialist_outcome", run_specialist_outcome)
    return state


def test_writer_classification(services, tmp_path):
    from engine.agents.delegation.writers import agent_write_kind

    context = make_context(services, make_project(tmp_path / "p"))
    assert agent_write_kind("coder", context) == "edits"
    assert agent_write_kind("explorer", context) == agent_write_kind("email", context) == ""
    # write_file / run_python / run_shell write files in the folder they work in (audit 2026-10-14 item 2)
    assert agent_write_kind("researcher", context) == agent_write_kind("documents", context) == "files"
    assert agent_write_kind("no-such-agent", context) == ""


def test_second_coder_on_same_file_runs_isolated(services, tmp_path, monkeypatch):
    from engine.tools.orchestration.delegation import DelegateParallelTool

    project = make_project(tmp_path / "proj")
    state = scripted_coders(monkeypatch, project)
    context = make_context(services, project)
    result = asyncio.run(DelegateParallelTool().run({"tasks": [
        {"agent": "coder", "task": "first edit"},
        {"agent": "coder", "task": "second edit"},
        {"agent": "explorer", "task": "where is add?"}]}, context))

    assert state["max_active"] == 1
    in_place = [call for call in state["calls"] if call[0] == "coder" and not call[2]]
    isolated = [call for call in state["calls"] if call[0] == "coder" and call[2]]
    assert len(in_place) == 1 and len(isolated) == 1
    assert ("explorer", "where is add?", False) in state["calls"]          # explorers unchanged
    content = (project / "calc.py").read_text()
    assert content.count("# coder") == 1 and "first edit" in content     # only the first writer touched the project
    assert result.cards and len(result.cards) == 1                        # the second one's diff, to apply or discard
    assert "another agent of this call was editing the project" in result.output
    assert services.worktrees.list() == []


def test_explicitly_isolated_tasks_keep_one_in_place_writer(services, tmp_path, monkeypatch):
    from engine.tools.orchestration.delegation import plan_writers

    context = make_context(services, make_project(tmp_path / "proj"))
    modes = plan_writers([{"agent": "coder", "task": "a", "isolated": True}, {"agent": "explorer", "task": "b"},
                          {"agent": "coder", "task": "c"}, {"agent": "coder", "task": "d"}], context)
    assert modes == ["isolated", "in_place", "in_place", "forced_isolated"]


def test_without_project_writers_run_one_at_a_time(services, tmp_path, monkeypatch):
    from engine.tools.orchestration.delegation import DelegateParallelTool, plan_writers

    workspace = make_project(tmp_path / "ws")
    state = scripted_coders(monkeypatch, None, workspace)
    context = make_context(services, None)
    tasks = [{"agent": "coder", "task": "first edit"}, {"agent": "coder", "task": "second edit"},
             {"agent": "explorer", "task": "look"}]
    assert plan_writers(tasks, context) == ["serial", "serial", "in_place"]
    result = asyncio.run(DelegateParallelTool().run({"tasks": tasks}, context))
    assert state["max_active"] == 1 and not result.cards
    assert (workspace / "calc.py").read_text().count("# coder") == 2     # both applied, never at the same time


def test_single_writer_is_unchanged(services, tmp_path, monkeypatch):
    from engine.tools.orchestration.delegation import plan_writers

    context = make_context(services, make_project(tmp_path / "proj"))
    assert plan_writers([{"agent": "coder", "task": "a"}, {"agent": "email", "task": "b"},
                         {"agent": "explorer", "task": "c"}], context) == ["in_place"] * 3
