"""
Parallel writers (engine/agents/delegation/writers.py, Tool.project_writes; audit 2026-10-14 item 2): every tool that
can write the folder an agent works in is classified by its own declaration, and delegate_parallel never runs two such
agents in the same folder at once: an editor of the project's files goes to a worktree when isolation is possible, any
other writer takes turns with the first one. Agents that never write keep running alongside.
"""

from __future__ import annotations

import asyncio
import dataclasses
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.tools.framework.base import PROJECT_EDITS, PROJECT_FILES, ToolContext, project_writes_of
from engine.tools.framework.registry import ToolRegistry

EDITORS = {"edit_file", "multi_edit", "apply_patch", "replace_symbol", "refactor", "edit_notebook", "undo_changes",
           "try_candidates", "arena", "team_task"}


def _context(services, project: Path | None = None) -> ToolContext:
    async def emit(event):
        return None

    conversation = services.conversations.create_conversation()
    return ToolContext(conversation_id=conversation["id"], model_name="m", services=services, emit=emit,
                       project_root=project)


@pytest.fixture()
def agents():
    """Domain agents built from the sample: one per writing tool of the audit, one that only reads."""
    from engine.domains.framework import dependencies, registry
    from tests.support.samples.domain_agent_sample import AGENT

    def make(name, tools, **fields):
        return registry.register(dataclasses.replace(AGENT, name=name, tools=("read_file", *tools), **fields))

    made = [make("patcher", ("apply_patch",)), make("symbols", ("replace_symbol",)),
            make("notebooks", ("edit_notebook",)), make("scripter", ("run_python",)), make("reader", ()),
            make("delegator", (), can_call=("scripter",)),
            make("factory", (), agent_tools=(lambda: None,))]
    dependencies.clear_cache()
    yield {agent.name for agent in made}
    for agent in made:
        registry.unregister(agent.name)
    dependencies.clear_cache()


def test_every_registered_tool_declares_how_it_writes():
    for tool in ToolRegistry().all():
        kind = project_writes_of(tool)
        assert kind in (PROJECT_EDITS, PROJECT_FILES, ""), tool.name
        if tool.path_scope in ("file_write", "shell"):
            assert kind, f"{tool.name} writes by its path scope"
        if tool.read_only:
            assert not kind, f"{tool.name} is read-only"
    kinds = {tool.name: project_writes_of(tool) for tool in ToolRegistry().all()}
    assert {name for name, kind in kinds.items() if kind == PROJECT_EDITS} == EDITORS
    for name in ("write_file", "run_python", "run_shell", "python_session", "shell_session", "run_tests", "git_commit",
                 "extract_archive", "install_package", "edit_sqlite", "audio_file", "keyboard_type"):
        assert kinds[name] == PROJECT_FILES, name


def test_mcp_tools_are_writers_whatever_their_hints_say():
    from engine.integrations.mcp_bridge import McpTool

    connection = SimpleNamespace(name="fs")

    def remote(name, annotations=None):
        return McpTool(connection, SimpleNamespace(name=name, description=name, inputSchema={},
                                                   annotations=annotations))
    assert project_writes_of(remote("write_file")) == PROJECT_FILES
    # readOnlyHint is an unverified hint: it never loosens the parallel-writer scheduling (it is kept as a hint)
    read_only = remote("list_dir", {"readOnlyHint": True})
    assert project_writes_of(read_only) == PROJECT_FILES and read_only.remote.annotations.read_only_hint is True
    assert project_writes_of(remote("search", SimpleNamespace(readOnlyHint=True, destructiveHint=None))) == PROJECT_FILES


def test_the_audits_patch_and_symbol_writers_never_share_the_project(services, tmp_path, agents):
    from engine.agents.delegation.writers import agent_write_kind
    from engine.tools.orchestration.delegation import plan_writers

    context = _context(services, tmp_path)
    assert [agent_write_kind(name, context) for name in ("patcher", "symbols", "notebooks")] == [PROJECT_EDITS] * 3
    assert plan_writers([{"agent": "patcher", "task": "a"}, {"agent": "symbols", "task": "b"}],
                        context) == ["in_place", "forced_isolated"]
    assert plan_writers([{"agent": "patcher", "task": "a"}, {"agent": "symbols", "task": "b"}],
                        _context(services)) == ["serial", "serial"]                  # no project: one at a time


def test_agents_that_write_by_running_code_take_turns(services, tmp_path, agents):
    from engine.agents.delegation.writers import agent_write_kind
    from engine.tools.orchestration.delegation import plan_writers

    context = _context(services, tmp_path)
    assert agent_write_kind("scripter", context) == PROJECT_FILES
    assert agent_write_kind("delegator", context) == PROJECT_FILES           # its helper writes the same folder
    assert agent_write_kind("factory", context) == PROJECT_FILES             # a tool factory that is not a class
    assert agent_write_kind("reader", context) == ""
    assert plan_writers([{"agent": "coder", "task": "a"}, {"agent": "scripter", "task": "b"},
                         {"agent": "reader", "task": "c"}], context) == ["serial", "serial", "in_place"]
    assert plan_writers([{"agent": "scripter", "task": "a"}, {"agent": "coder", "task": "b"},
                         {"agent": "reader", "task": "c"}], context) == ["in_place", "forced_isolated", "in_place"]
    services.settings.agent.nested_delegation = False
    assert agent_write_kind("delegator", context) == ""


def test_serial_writers_never_overlap_and_readers_still_run_alongside(services, tmp_path, monkeypatch, agents):
    from engine.agents.delegation.outcome import SpecialistOutcome
    from engine.tools.orchestration.delegation import DelegateParallelTool

    state = {"writing": 0, "most": 0, "overlapped_reader": False}

    async def run_specialist_outcome(agent, task, context, isolation=None, accept=False):
        writer = agent != "reader"
        if not writer and state["writing"]:
            state["overlapped_reader"] = True                # it started while a writer was at work
        state["writing"] += writer
        state["most"] = max(state["most"], state["writing"])
        await asyncio.sleep(0.05)
        state["writing"] -= writer
        return SpecialistOutcome(agent, f"{agent} done", [])

    monkeypatch.setattr("engine.agents.specialists.specialist_runner.run_specialist_outcome", run_specialist_outcome)
    result = asyncio.run(DelegateParallelTool().run({"tasks": [
        {"agent": "coder", "task": "edit"}, {"agent": "scripter", "task": "compute"},
        {"agent": "reader", "task": "read"}]}, _context(services, tmp_path)))
    assert state["most"] == 1 and state["overlapped_reader"]
    assert all(f"{agent} done" in result.output for agent in ("coder", "scripter", "reader"))
