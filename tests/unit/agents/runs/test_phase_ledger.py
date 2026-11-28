"""
Seconds per phase of a turn and the selector decisions (engine/agents/runs/phase_ledger.py), with a fake clock: the
phases partition the turn, the categories group them, candidate validity is read generically, and the tracker's
final statistics carry them.
"""

from __future__ import annotations

from types import SimpleNamespace

from engine.agents.runs import activity
from engine.agents.runs.phase_ledger import (CATEGORIES, PhaseLedger, candidate_valid, category_of, note_selection,
                                             selection)


class Clock:
    def __init__(self):
        self.now = 100.0

    def __call__(self):
        return self.now


def test_categories_of_the_activity_phases():
    assert category_of("queued") == category_of("waiting_gpu") == category_of("loading_model") == "waiting_loading"
    assert category_of("reading_prompt") == "prefill"
    assert category_of("thinking") == category_of("writing") == "generation"
    assert category_of("tool:search_code") == category_of("tool:web_search") == "tools_search"
    assert category_of("tool:run_tests") == category_of("verifying") == category_of("reviewing") == "tests_review"
    assert category_of("waiting_permission") == "permission"
    assert category_of("working") == category_of("something new") == "other"


def test_the_phases_partition_the_turn():
    ledger = PhaseLedger("queued", 0.0)
    for phase, at in (("reading_prompt", 2.0), ("writing", 3.5), ("tool:read_file", 8.0), ("tool:run_tests", 9.0),
                      ("reading_prompt", 15.0), ("writing", 15.5), ("verifying", 20.0)):
        assert ledger.switch(phase, at) == at
    seconds = ledger.categories(30.0)
    assert set(seconds) == set(CATEGORIES)
    assert seconds["waiting_loading"] == 2.0 and seconds["prefill"] == 2.0 and seconds["generation"] == 9.0
    assert seconds["tools_search"] == 1.0 and seconds["tests_review"] == 16.0
    assert sum(seconds.values()) == 30.0


def test_the_tracker_keeps_the_seconds_per_phase_in_its_final_statistics():
    clock, sent = Clock(), []
    tracker = activity.ActivityTracker(sent.append, clock=clock)
    tracker.activate()
    clock.now += 1.0
    tracker.set_phase(activity.READING_PROMPT)
    clock.now += 2.0
    tracker.set_phase(activity.WRITING)
    clock.now += 3.0
    tracker.set_phase(activity.TOOL_PREFIX + "run_tests")
    clock.now += 4.0
    tracker._finish()
    phases = tracker.final["phases"]["seconds"]
    assert phases["prefill"] == 2.0 and phases["generation"] == 3.0 and phases["tests_review"] == 4.0
    assert phases["other"] == 1.0 and tracker.final["elapsed_s"] == 10.0


def test_candidate_validity_explicit_eligibility_wins():
    assert candidate_valid({"eligible": False, "tests_ran": True, "tests_passed": 3}) is False
    assert candidate_valid({"valid": True, "status": "failed"}) is True
    assert candidate_valid({"eligibility": {"eligible": False}}) is False
    assert candidate_valid({"eligibility": "eligible"}) is True
    assert candidate_valid({"ineligible_reason": "touches a protected file", "tests_ran": True,
                            "tests_passed": 2, "files": [{"path": "a"}]}) is False


def test_candidate_validity_from_the_attempt_results():
    done = {"status": "done", "files": [{"path": "a.py"}]}
    assert candidate_valid({**done, "tests_ran": True, "tests_passed": 4}) is True
    assert candidate_valid({**done, "tests_ran": True, "tests_passed": 4, "tests_failed": 1}) is False
    assert candidate_valid({**done, "tests_ran": True, "tests_passed": 0}) is False      # zero tests is not a pass
    assert candidate_valid({**done, "repro_ran": True, "repro_passed": False}) is False
    assert candidate_valid({**done, "repro_ran": True, "repro_passed": True}) is True
    assert candidate_valid(done) is None                                                  # no evidence: unknown
    assert candidate_valid({"status": "timeout", "files": [{"path": "a"}]}) is False
    assert candidate_valid({"status": "done"}) is False                                   # no change
    attempt = SimpleNamespace(number=2, status="done", files=[{"path": "a"}], tests_ran=True, tests_passed=1,
                              tests_failed=0, tests_errors=0, error="")
    assert candidate_valid(attempt) is True


def test_a_selection_records_validity_and_the_discarded_time():
    good = {"number": 1, "status": "done", "files": [1], "tests_ran": True, "tests_passed": 2, "duration_s": 30}
    bad = {"number": 2, "status": "done", "files": [1], "tests_ran": True, "tests_failed": 1, "duration_s": 50}
    decision, discarded = selection("arena", [good, bad], 2)
    assert decision == {"selector": "arena", "candidates": 2, "valid": 1, "unknown": 0, "chosen": 2,
                        "chosen_valid": False}
    assert discarded == 30


def test_note_selection_goes_to_the_running_turn_and_is_a_no_op_without_one():
    good = {"number": 1, "status": "done", "files": [1], "tests_ran": True, "tests_passed": 2, "duration_s": 12}
    other = {"number": 2, "status": "timeout", "duration_s": 40}
    activity.install(None)
    assert note_selection("arena", [good, other], 1)["chosen_valid"] is True       # nothing to record into
    tracker = activity.ActivityTracker(lambda event: None, clock=Clock())
    activity.install(tracker)
    try:
        note_selection("best_of_n", [good, other], 1)
    finally:
        activity.install(None)
    summary = tracker.ledger.summary(tracker._clock())
    assert summary["failed_attempts_s"] == 40.0 and summary["selections"][0]["selector"] == "best_of_n"
    assert note_selection("arena", object(), 1) is None                           # never raises
