"""A review fix round that cannot fit the time left is not started (engine/agents/strategy/fix_round_budget.py)."""

from types import SimpleNamespace

from engine.agents.strategy import strategy_budget
from engine.agents.strategy.fix_round_budget import FIX_ROUND_STEPS, fix_round_late


class Budget(strategy_budget.TurnBudget):
    def __init__(self, left, step_s):
        self._left, self._step = left, step_s
        self.mode, self.measured, self.budget_s = strategy_budget.MODE_AUTO, True, 300.0
        self.decisions, self.trace, self.recorder = [], None, None

    def remaining(self):
        return self._left

    def speeds(self, model=None):
        return SimpleNamespace(step_s=lambda: self._step, describe=lambda: {})


def test_skipped_when_two_steps_do_not_fit_the_time_left():
    assert "review fix round skipped" in fix_round_late(SimpleNamespace(strategy_budget=Budget(left=7, step_s=20)))
    assert fix_round_late(SimpleNamespace(strategy_budget=Budget(left=600, step_s=20))) == ""
    assert FIX_ROUND_STEPS == 2


def test_unknown_speed_or_no_budget_changes_nothing():
    assert fix_round_late(SimpleNamespace(strategy_budget=None)) == ""
    budget = Budget(left=1, step_s=20)
    budget.speeds = lambda model=None: None
    assert fix_round_late(SimpleNamespace(strategy_budget=budget)) == ""
