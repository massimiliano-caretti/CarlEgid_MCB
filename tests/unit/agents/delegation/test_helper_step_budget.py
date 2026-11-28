"""
The step budget a delegated run shares with its helpers (engine/agents/delegation/helpers.py, audit 2026-10-14 item 10):
a spent budget leaves 0 steps (never "one more"), a new helper call is refused before anything runs, a helper's retry
fits in what is left, and the steps of a helper that fails still count for its caller.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from tests.unit.agents.chat.test_agents_turns import setup
from tests.unit.agents.delegation.test_delegation import _context, _turn_state
from tests.unit.agents.chat.test_workflow_examples import call


def _caller(max_steps: int, steps: int, external: int = 0):
    return SimpleNamespace(_config=SimpleNamespace(max_steps=max_steps), steps=steps, external_steps=external)


def _helper_context(services, project=None, parent=None, delegation=None):
    context = _context(services, project, delegation)
    context.delegation_depth, context.delegation_helpers = 1, ("researcher", "email")
    context.agent_label = "tcaller"
    context.delegation_loop = parent
    return context


def test_remaining_steps_at_the_boundary():
    from engine.agents.delegation.helpers import remaining_steps

    assert remaining_steps(_caller(10, 4, 5)) == 1
    assert remaining_steps(_caller(10, 4, 6)) == 0            # spent: 0, not one more step
    assert remaining_steps(_caller(10, 7, 6)) == 0            # already beyond: still 0
    assert remaining_steps(None) is None


def test_a_spent_budget_refuses_the_helper_call_before_it_is_counted(services):
    from engine.domains.framework.gate_moves import helper_refusal

    context = _helper_context(services, parent=_caller(6, 6))
    refusal = helper_refusal(context, "researcher")
    assert "step budget is used up" in refusal and getattr(context, "helper_calls", 0) == 0
    context.delegation_loop = _caller(6, 5)                   # one step left: the call may start, and is counted
    assert helper_refusal(context, "researcher") == "" and context.helper_calls == 1


def test_delegate_task_with_a_spent_budget_runs_nothing(services, tmp_path, monkeypatch):
    from engine.tools.orchestration.delegation import DelegateTaskTool

    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    context = _helper_context(services, project, parent=_caller(4, 3, 1))
    start = len(seen)
    result = asyncio.run(DelegateTaskTool().run({"agent": "researcher", "task": "find it"}, context))
    assert not result.ok and "step budget is used up" in result.output and len(seen) == start


def test_the_runner_itself_refuses_a_helper_without_steps(services, tmp_path, monkeypatch):
    from engine.agents.specialists.specialist_runner import run_specialist_outcome

    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    start = len(seen)
    outcome = asyncio.run(run_specialist_outcome("researcher", "find it", _helper_context(services, project,
                                                                                         parent=_caller(3, 3))))
    assert outcome.status == "error" and "step budget is used up" in outcome.report and len(seen) == start


def test_a_helper_retry_never_goes_beyond_the_callers_budget(services, tmp_path, monkeypatch):
    from engine.agents.specialists.specialist_runner import run_specialist_outcome

    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    services.settings.agent.specialists = {"email": {"max_steps": 2}}
    services.permissions.set_policy("read_file", "auto")
    (project / "a.txt").write_text("alpha", encoding="utf-8")
    (project / "b.txt").write_text("beta", encoding="utf-8")
    fake.scripts = [call("read_file", path=str(project / "a.txt")), call("read_file", path=str(project / "b.txt")),
                    {"message": {"content": "All done."}, "done": True}]
    parent = _caller(3, 1)                                    # 2 steps left: the helper's own run uses both
    context = _helper_context(services, project, parent=parent, delegation=_turn_state(effort="normal"))
    outcome = asyncio.run(run_specialist_outcome("email", "read the two notes", context, accept=True))
    assert outcome.status == "step_limit" and not outcome.retried
    assert parent.external_steps == 2                          # exactly the caller's budget, not one step more


def test_a_failing_helper_still_charges_its_steps(services, tmp_path, monkeypatch):
    from engine.agents.loop.agent_loop import AgentLoop
    from engine.agents.specialists.specialist_runner import run_specialist_outcome

    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)

    async def broken_run(self):
        self.steps += 2
        raise RuntimeError("the model went away")

    monkeypatch.setattr(AgentLoop, "run", broken_run)
    parent = _caller(10, 1)
    with pytest.raises(RuntimeError):
        asyncio.run(run_specialist_outcome("researcher", "find it", _helper_context(services, project, parent=parent)))
    assert parent.external_steps == 2
