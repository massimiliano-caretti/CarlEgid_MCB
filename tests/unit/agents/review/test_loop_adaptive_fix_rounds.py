"""
TODO I6: adaptive fix-round budget (engine/agents/review/levels.py extra_fix_round, coordinator review_coding_turn;
agent.fix_rounds_adaptive: off by default).

  - off (default): the level's rounds exactly (standard 2, light 1), whatever the failures do;
  - on: one more round each time while the failure count decreases and the measured round time fits the turn's time
    budget; no progress, the ceiling, no time left or no known budget stop it; each decision is recorded on the run;
  - the fix note and the verification card count the extra rounds.
"""

from __future__ import annotations

import asyncio
import time
from types import SimpleNamespace

import pytest

from engine.agents.strategy import strategy_budget
from engine.agents.review import levels
from engine.agents.review.coordinator import review_coding_turn
from tests.unit.agents.review.test_review_layer import FakeLoop, collect_events, fake_context


# --------------------------------------------------------------------------- #
# The decision
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("kwargs, grant, reason", [
    (dict(used=1, failure_counts=[5, 4]), False, ""),                                   # base rounds not used up
    (dict(used=2, failure_counts=[5, 4]), True, "failures decreasing (5 -> 4)"),
    (dict(used=2, failure_counts=[5, 5]), False, "no progress"),
    (dict(used=2, failure_counts=[4, 6]), False, "no progress"),
    (dict(used=2, failure_counts=[3, 0]), False, "nothing left"),
    (dict(used=2, failure_counts=[4]), False, "no failure count"),
    (dict(used=6, failure_counts=[5, 4]), False, "ceiling reached (6)"),
    (dict(used=2, failure_counts=[5, 4], remaining_s=100.0), False, "time budget"),        # round of 70 s (below)
    (dict(used=2, failure_counts=[5, 4], remaining_s=80.0), False, "time budget"),         # 60 s * 1.5 = 90 > 80
    (dict(used=2, failure_counts=[5, 4], remaining_s=None), False, "no time budget"),
    (dict(used=2, failure_counts=[5, 4], round_seconds=None), False, "no measured round"),
    (dict(used=0, base_rounds=0, failure_counts=[5, 4]), False, ""),                      # level off: never
])
def test_extra_fix_round(kwargs, grant, reason):
    arguments = {"used": 2, "base_rounds": 2, "ceiling": 6, "failure_counts": [], "round_seconds": 60.0,
                 "remaining_s": 1000.0, **kwargs}
    if arguments["remaining_s"] == 100.0:
        arguments["round_seconds"] = 70.0                   # 70 * ROUND_TIME_MARGIN = 105 > 100
    granted, text = levels.extra_fix_round(**arguments)
    assert granted is grant and reason in text and (bool(text) or not reason)


def test_settings_default_off():
    from engine.core.settings import AgentSettings

    agent = AgentSettings()
    assert agent.fix_rounds_adaptive is False and agent.fix_rounds_ceiling == levels.DEFAULT_FIX_ROUNDS_CEILING
    assert not levels.adaptive_enabled(SimpleNamespace(agent=agent))
    assert levels.fix_rounds_ceiling(SimpleNamespace(agent=SimpleNamespace(fix_rounds_ceiling="x"))) == 6


# --------------------------------------------------------------------------- #
# The coordinator
# --------------------------------------------------------------------------- #

class Recorder:
    def __init__(self):
        self.decisions = []

    def decision(self, kind, text="", **data):
        self.decisions.append((kind, text, data))


def budgeted_loop(budget_s=3600.0):
    loop = FakeLoop()
    loop.task_recorder = Recorder()
    store = SimpleNamespace(entry=lambda model, machine: None)
    loop.strategy_budget = strategy_budget.TurnBudget(store=store, model="m", machine="x", mode="auto",
                                                      budget_s=budget_s, budget_source="request",
                                                      started=time.monotonic())
    return loop


def context_with(tmp_path, adaptive, ceiling=6):
    context = fake_context(tmp_path)
    context.services.settings = SimpleNamespace(agent=SimpleNamespace(fix_rounds_adaptive=adaptive,
                                                                      fix_rounds_ceiling=ceiling))
    return context


def run_review(tmp_path, loop, counts, *, adaptive, level="light", ceiling=6):
    """Light level (no independent reviewer): check i reports counts[i] problems (the last one repeats)."""
    calls = {"verify": 0}

    async def verify(loop, context, request, answer, model, review=True):
        index = min(calls["verify"], len(counts) - 1)
        calls["verify"] += 1
        return [f"calc.py: problem {i}" for i in range(counts[index])]

    events = []
    emit = asyncio.run(collect_events(events))
    outcome = asyncio.run(review_coding_turn(loop, context_with(tmp_path, adaptive, ceiling), user_text="fix it",
                                             final_text="first", model_name="m", level=level, emit=emit,
                                             verify=verify, diff_fn=lambda ctx: ""))
    return outcome, calls["verify"]


def test_off_keeps_the_rounds_of_the_level(tmp_path):
    for level, rounds in (("light", 1), ("standard", 2)):
        loop = budgeted_loop()
        outcome, checks = run_review(tmp_path, loop, [9, 7, 5, 3, 1, 0], adaptive=False, level=level)
        assert outcome.rounds == rounds and loop.runs == rounds and checks == rounds + 1
        assert not loop.task_recorder.decisions or all(d[0] == "fix_round" for d in loop.task_recorder.decisions)


def test_on_more_rounds_while_the_failures_decrease_then_stop_on_no_progress(tmp_path):
    loop = budgeted_loop()
    outcome, checks = run_review(tmp_path, loop, [5, 4, 3, 3], adaptive=True)
    # light: 1 round of the level + 2 extra (5 -> 4, 4 -> 3), then 3 -> 3 = no progress
    assert outcome.rounds == 3 and loop.runs == 3 and checks == 4
    budget = [d for d in loop.task_recorder.decisions if d[0] == "fix_round_budget"]
    assert [d[2]["granted"] for d in budget] == [True, True, False] and "no progress" in budget[-1][1]
    assert "round 1 of 1" in loop.notes[0] and "round 3 of 3" in loop.notes[-1]

    # Fixed: no round left to ask for
    loop = budgeted_loop()
    outcome, checks = run_review(tmp_path, loop, [5, 2, 0], adaptive=True)
    assert outcome.rounds == 2 and checks == 3


def failed_output(failed):
    return (f"Tests (pytest): THERE ARE FAILURES - 3 passed, {failed} failed, 0 errors, 0 skipped\nCommand: pytest\n\n"
            "[1] tests/test_calc.py::test_div\nE assert 1 == 2")


def test_on_after_the_in_loop_gate_used_the_rounds_the_test_runs_tell_the_progress(tmp_path):
    """Standard level: the verification gate inside the loop already used both rounds; tests went 3 -> 1 failing."""
    def scenario(adaptive):
        loop = budgeted_loop()
        loop.strategy_budget.started -= 30                 # the turn so far: the estimate of one round
        loop.tool_log = [("run_tests", False), ("edit_file", True), ("run_tests", False)]
        loop.tool_outputs = [failed_output(3), "ok", failed_output(1)]
        loop.edit_log_indexes = {1}
        session = SimpleNamespace(fix_rounds=2)

        async def verify(*args, **kwargs):
            return ["calc.py: test_div still fails"]

        emit = asyncio.run(collect_events([]))
        outcome = asyncio.run(review_coding_turn(loop, context_with(tmp_path, adaptive), user_text="fix it",
                                                 final_text="first", model_name="m", level="standard", emit=emit,
                                                 verify=verify, diff_fn=lambda ctx: "", verification=session))
        return loop, outcome

    loop, outcome = scenario(False)
    assert outcome.rounds == 2 and loop.runs == 0                           # today: nothing more
    loop, outcome = scenario(True)
    # 1 failing test + 1 problem now vs 3 + 1 before: one extra round; then the same count: no progress, stop
    assert outcome.rounds == 3 and loop.runs == 1
    budget = [d for d in loop.task_recorder.decisions if d[0] == "fix_round_budget"]
    assert [d[2]["granted"] for d in budget] == [True, False] and budget[0][2]["failures"] == [4, 2]


def test_on_stops_at_the_ceiling_and_without_time(tmp_path):
    loop = budgeted_loop()
    outcome, _ = run_review(tmp_path, loop, [9, 8, 7, 6, 5, 4, 3, 2], adaptive=True, ceiling=3)
    assert outcome.rounds == 3 and "ceiling" in loop.task_recorder.decisions[-1][1]

    loop = budgeted_loop(budget_s=100.0)
    one_round = loop.run

    async def a_round_that_spends_the_budget(*args, **kwargs):
        loop.strategy_budget.started -= 100.0
        return await one_round(*args, **kwargs)

    loop.run = a_round_that_spends_the_budget
    outcome, _ = run_review(tmp_path, loop, [9, 8, 7], adaptive=True)
    assert outcome.rounds == 1 and "time budget" in loop.task_recorder.decisions[-1][1]

    loop = budgeted_loop(budget_s=1e-6)                   # the caller's deadline is over: not even the level's round
    outcome, _ = run_review(tmp_path, loop, [9, 8, 7], adaptive=True)
    assert outcome.rounds == 0 and loop.runs == 0 and any("time limit of the turn" in str(line) for line in outcome.skipped)

    loop = FakeLoop()                                     # no time budget known: today's rounds
    outcome, _ = run_review(tmp_path, loop, [9, 8, 7], adaptive=True)
    assert outcome.rounds == 1
