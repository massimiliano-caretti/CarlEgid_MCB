"""
Eligibility-first selection of alternative attempts (audit 2026-10-29, I220 P0 a): a test regression is a mandatory
criterion, never a soft score that a judge rating or a small diff can compensate. Covers the arena ranking, the hybrid
verifier's pick (arena / best-of-N / tree search), the agentless selector and try_candidates' rank key.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from engine.coding.strategies.arena import (
    ArenaRecord, AttemptResult, attempt_rank_key, candidate_rank_key, eligibility_problem, score_attempt,
)

GREEN = {"passed": 100, "failed": 0, "errors": 0, "output": ""}


def attempt(number, passed, failed=0, errors=0, judge=5, diff=20, **extra) -> AttemptResult:
    result = AttemptResult(number, status=extra.pop("status", "done"), changes=[{}], tests_ran=extra.pop("ran", True),
                           tests_passed=passed, tests_failed=failed, tests_errors=errors, judge_rating=judge,
                           diff_lines=diff, **extra)
    result.score = score_attempt(result, tests_available=True)
    return result


def record(*attempts, baseline=GREEN) -> ArenaRecord:
    return ArenaRecord("a" * 12, "c", "/tmp", "task", baseline_tests=baseline, attempts=list(attempts))


def expert_probe() -> tuple[AttemptResult, AttemptResult]:
    """The audit's probe: 100 passed, judge 1, 400 lines vs 99 passed + 1 failed, judge 10, 10 lines."""
    return attempt(1, 100, judge=1, diff=400), attempt(2, 99, failed=1, judge=10, diff=10)


@pytest.mark.parametrize("order", [(0, 1), (1, 0)])
def test_the_regression_never_wins_whatever_the_order(order):
    valid, regressed = expert_probe()
    assert regressed.score > valid.score                     # the soft score still prefers it (99.5 vs 63.0)...
    pair = [(valid, regressed)[i] for i in order]
    assert record(*pair).ranking()[0] is valid                # ...but it is not eligible
    assert min(pair, key=attempt_rank_key) is valid           # the probe's call, without a baseline
    assert min(pair, key=lambda a: attempt_rank_key(a, GREEN, True)) is valid
    assert "1 failing tests introduced" in record(*pair).not_eligible(regressed)


def test_pre_existing_failures_are_separated_from_introduced_ones():
    baseline = {"passed": 98, "failed": 2, "errors": 0}
    same = attempt(1, 98, failed=2, judge=3, diff=300)       # the two old failures: eligible
    worse = attempt(2, 97, failed=2, errors=1, judge=10, diff=5)
    better = attempt(3, 99, failed=1, judge=2, diff=200)
    assert eligibility_problem(same, baseline, True) == "" and eligibility_problem(better, baseline, True) == ""
    assert "1 failing tests introduced" in eligibility_problem(worse, baseline, True)
    assert [a.number for a in record(same, worse, better, baseline=baseline).ranking()] == [3, 1, 2]
    # without a baseline the failures cannot be told apart: every one counts as introduced
    assert "no baseline" in eligibility_problem(same, None, True)


def test_no_tests_available_and_tests_not_run():
    untested = attempt(1, 0, ran=False, judge=8)
    assert eligibility_problem(untested, None, tests_available=False) == ""       # nothing to run: eligible
    assert eligibility_problem(untested, GREEN, tests_available=True) == "the tests did not run"
    ran = attempt(2, 100, judge=1, diff=300)
    assert record(untested, ran).ranking()[0] is ran
    emptied = attempt(3, 0)                                   # tests ran but none was collected any more
    assert "no test ran" in eligibility_problem(emptied, GREEN, True)


def test_errors_and_the_reproduction_test_are_mandatory():
    timed_out = attempt(1, 100, judge=10, status="timeout", error="time budget of 900 s exhausted")
    repro = attempt(2, 100, judge=10, repro_ran=True, repro_passed=False)
    plain = attempt(3, 100, judge=1, diff=390)
    assert "run ended with an error" in eligibility_problem(timed_out, GREEN, True)
    assert eligibility_problem(repro, GREEN, True) == "the reproduction test fails"
    assert record(timed_out, repro, plain).ranking()[0] is plain


def _context():
    services = SimpleNamespace(settings=SimpleNamespace(agent=SimpleNamespace(arena_critic_model="")))

    async def status(text):
        return None

    return SimpleNamespace(services=services, status=status)


def test_verify_and_pick_picks_only_an_eligible_attempt():
    from engine.agents.specialists.arena_runner.running import verify_and_pick

    valid, regressed = expert_probe()
    arena = record(regressed, valid)
    assert asyncio.run(verify_and_pick(_context(), arena, cross_tests=False, pairwise=False)) == 1
    assert arena.validated is True and arena.auto_pick == 1 and arena.public()["best_attempt"] == 1


def test_all_ineligible_is_partial_never_a_validated_winner():
    from engine.agents.specialists.arena_runner.running import arena_summary, verify_and_pick
    from engine.agents.specialists.arena_turn import summary_line

    arena = record(attempt(1, 99, failed=1, judge=10), attempt(2, 98, failed=2, judge=9))
    arena.status = "ready"
    assert asyncio.run(verify_and_pick(_context(), arena, cross_tests=False, pairwise=False)) is None
    assert arena.validated is False and arena.auto_pick is None
    assert arena.pick_reason.startswith("no attempt passed the mandatory checks") and "attempt 2:" in arena.pick_reason
    public = arena.public()
    assert public["best_attempt"] is None and public["validated"] is False
    assert all(a["not_eligible"] for a in public["attempts"])
    summary = arena_summary(arena, 6000)
    assert "NO ATTEMPT IS VALIDATED" in summary and "Automatic pick" not in summary
    assert "NOT ELIGIBLE (partial, not verified)" in summary
    assert "none is validated" in summary_line(arena, 10) and "Best:" not in summary_line(arena, 10)


def test_agentless_select_requires_the_related_tests_to_run():
    from engine.coding.strategies.agentless import Candidate, select

    ran, not_ran = Candidate(1, 0.2, "h"), Candidate(2, 0.2, "h")
    ran.tests_ran, ran.failures, ran.diff = True, 1, "+a\n+b\n"
    not_ran.diff = "+a\n"
    assert select([not_ran, ran], baseline_failures=1) is ran
    assert select([not_ran], baseline_failures=1) is None
    assert select([not_ran], baseline_failures=None) is not_ran          # no related tests at all: unchanged
    ran.failures = 2
    assert select([ran], baseline_failures=1) is None                    # one failure introduced


def test_candidate_rank_key_puts_regressions_last():
    assert candidate_rank_key(5, None, introduced=False) > candidate_rank_key(50, None, introduced=True)
    assert candidate_rank_key(5, None) > candidate_rank_key(50, False)
    assert candidate_rank_key(6, None) > candidate_rank_key(5, None)
