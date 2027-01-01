"""The work before the first step, capped against a request's time budget (agent.pre_step_budget_share)."""

import time
from types import SimpleNamespace

from engine.agents.strategy import pre_step_budget as budget


def test_no_share_or_no_budget_means_no_cap():
    assert budget.deadline(0, 900, 0) is None and budget.deadline(0.08, None, 0) is None
    assert budget.deadline(0.08, 1000, 100.0) == 180.0
    loop = SimpleNamespace()
    assert not budget.active(loop) and budget.limited(loop, 45) == 45 and budget.allows_model(loop, "x")


def test_model_steps_stop_near_the_cap_and_limits_shrink():
    events = []
    trace = SimpleNamespace(event=lambda kind, text, problem=False: events.append(kind))
    loop = SimpleNamespace(pre_step_deadline=time.monotonic() + 10, _trace=trace)
    assert not budget.allows_model(loop, "spec") and events == ["pre_step_skipped"]
    assert 5 <= budget.limited(loop, 45) <= 10
    assert budget.limited(SimpleNamespace(pre_step_deadline=time.monotonic() - 50), 45) == budget.MIN_DETERMINISTIC_S
    assert budget.allows_model(SimpleNamespace(pre_step_deadline=time.monotonic() + 60), "spec")
