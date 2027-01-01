"""Learned usefulness of the pre-act side questions (engine/agents/strategy/side_steps.py; P2-10 3b, 2026-10-25)."""

from types import SimpleNamespace

from engine.agents.strategy import side_steps, strategy_budget


def _loop(tmp_path, on=True):
    settings = SimpleNamespace(agent=SimpleNamespace(side_step_learning=on), paths=SimpleNamespace(data_dir=tmp_path))
    loop = SimpleNamespace(_services=SimpleNamespace(settings=settings), _trace=None)
    loop.strategy_budget = strategy_budget.TurnBudget.__new__(strategy_budget.TurnBudget)
    loop.strategy_budget.model, loop.strategy_budget.machine = "qwen3-coder:30b+llamacpp", "cpu20-gpu8g"
    return loop


def test_skipped_after_three_useless_outcomes_and_retried_one_in_five(tmp_path):
    loop = _loop(tmp_path)
    for _ in range(side_steps.FAILS_TO_SKIP):
        assert side_steps.should_run(loop, side_steps.LOCALIZATION)
        side_steps.record(loop, side_steps.LOCALIZATION, False)
    runs = [side_steps.should_run(loop, side_steps.LOCALIZATION) for _ in range(2 * side_steps.RETRY_EVERY)]
    assert runs.count(True) == 2 and runs[side_steps.RETRY_EVERY - 1] is True
    assert side_steps.should_run(loop, side_steps.SPEC)               # each step has its own record


def test_a_useful_outcome_learns_it_back(tmp_path):
    loop = _loop(tmp_path)
    for _ in range(side_steps.FAILS_TO_SKIP):
        side_steps.record(loop, side_steps.SPEC, False)
    assert not side_steps.should_run(loop, side_steps.SPEC)
    side_steps.record(loop, side_steps.SPEC, True)
    assert side_steps.should_run(loop, side_steps.SPEC)


def test_off_or_unknown_identity_always_runs(tmp_path):
    loop = _loop(tmp_path, on=False)
    for _ in range(5):
        side_steps.record(loop, side_steps.SPEC, False)
    assert side_steps.should_run(loop, side_steps.SPEC) and not (tmp_path / side_steps.FILE_NAME).exists()
    unknown = _loop(tmp_path)
    unknown.strategy_budget = None
    assert side_steps.should_run(unknown, side_steps.SPEC)
