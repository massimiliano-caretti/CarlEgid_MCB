"""A command may not take the whole of a turn with a real deadline (engine/tools/code/turn_deadline.py)."""

import asyncio
from types import SimpleNamespace

from engine.tools.code import turn_deadline as T
from engine.tools.code.execution import RunPythonTool
from tests.unit.tools.files.test_coding_line_range_edit import make_context


def budget(left, source="request"):
    return SimpleNamespace(budget_source=source, budget_s=300, remaining=lambda: left)


def test_the_limit_is_a_share_of_the_time_left_only_under_a_real_deadline():
    assert T.limit(SimpleNamespace(strategy_budget=budget(250)), 300) == 100
    assert T.limit(SimpleNamespace(strategy_budget=budget(20)), 300) == T.FLOOR_S
    assert T.limit(SimpleNamespace(strategy_budget=budget(100_000)), 300) == 300          # never longer than the setting
    for context in (SimpleNamespace(), SimpleNamespace(strategy_budget=None),
                    SimpleNamespace(strategy_budget=budget(10, source="default"))):
        assert T.limit(context, 300) == 300 and T.stopped_note(context, -1, 300, 300) == ""


def test_an_endless_loop_leaves_time_to_correct_it(services, tmp_path, monkeypatch):
    monkeypatch.setattr(T, "FLOOR_S", 1.0)
    context = make_context(services, tmp_path)
    context.strategy_budget = budget(5)
    result = asyncio.run(RunPythonTool().run({"code": "while True:\n    pass\n"}, context))
    assert not result.ok and "Timed out after 2 seconds" in result.output and "endless loop" in result.output
    assert asyncio.run(RunPythonTool().run({"code": "print(6 * 7)"}, context)).ok
