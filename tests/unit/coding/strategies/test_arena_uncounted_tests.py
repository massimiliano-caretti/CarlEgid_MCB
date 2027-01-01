"""
E001 (2026-11-14): one meaning of "the test command succeeded" and "a test passed" in the Arena. A raw test command
with exit code 0 and no count it printed used to be scored as one passed test (1, 0, 0); now it is an uncounted
success: tests_ran, no pass, no failure, tests_uncounted. Zero counts, unknown counts, failures and real counts stay
distinct in the ranking (score), the delivery (eligibility) and the words shown to the model and the user.
"""

from __future__ import annotations

from engine.agents.specialists.arena_runner.scoring import parse_test_outcome
from engine.coding.strategies import arena
from engine.coding.strategies.arena import ArenaRecord, AttemptResult, eligibility_problem, score_attempt

CHANGE = [{"path": "a.py", "before": "x = 1\n", "after": "x = 2\n"}]


def _attempt(number, passed=0, failed=0, uncounted=False, ran=True):
    attempt = AttemptResult(number, status="done", tests_ran=ran, tests_passed=passed, tests_failed=failed,
                            tests_uncounted=uncounted, judge_rating=5, diff_lines=4)
    attempt.changes = list(CHANGE)
    return attempt


def test_the_outcomes_stay_distinct():
    assert parse_test_outcome("all good", 0) == (0, 0, 0, True)
    assert parse_test_outcome("no tests ran", 0) == (0, 0, 0, False)
    assert parse_test_outcome("boom", 1) == (0, 1, 0, False)
    assert parse_test_outcome("===== 3 passed in 0.1s =====", 0) == (3, 0, 0, False)


def test_an_uncounted_success_scores_neutral_never_as_a_full_pass():
    counted, uncounted, failing = _attempt(1, passed=3), _attempt(2, uncounted=True), _attempt(3, failed=2)
    assert score_attempt(counted, True) > score_attempt(uncounted, True) > score_attempt(failing, True)
    assert score_attempt(uncounted, True) == score_attempt(_attempt(4, ran=False), False)   # as "no tests": neutral


def test_eligibility_does_not_call_an_uncounted_success_no_test():
    baseline = {"passed": 5, "failed": 0, "errors": 0}
    assert eligibility_problem(_attempt(1, uncounted=True), baseline, True) == ""
    assert eligibility_problem(_attempt(2), baseline, True) == "no test ran (the project had passing tests before)"


def test_the_words_say_what_is_known():
    assert arena.tests_words(_attempt(1, uncounted=True)) == "test command succeeded (number of tests unknown)"
    assert arena.tests_words(_attempt(2, passed=3, failed=1)) == "tests 3 passed / 1 failed / 0 errors"
    assert arena.tests_words(_attempt(3, passed=3, failed=1), compact=True) == "tests 3/4"
    assert arena.tests_words(_attempt(4, ran=False)) == "tests not run"


def test_old_records_load_and_new_ones_round_trip():
    record = ArenaRecord(id="a1", conversation_id="c", project_root="/p", task="t")
    record.attempts = [_attempt(1, uncounted=True)]
    assert ArenaRecord.from_json(record.to_json()).attempts[0].tests_uncounted is True
    old = record.to_json()
    old["attempts"][0].pop("tests_uncounted")                    # a record saved before E001
    assert ArenaRecord.from_json(old).attempts[0].tests_uncounted is False
