"""
Cost to an accepted change (engine/agents/runs/solution_cost.py): outcomes of fake coding turns, the failed turns in
the numerator, amendments after a regenerate / undo, selector accuracy and the persisted store. No model.
"""

from __future__ import annotations

from types import SimpleNamespace

from engine.agents.runs import activity, solution_cost as sc


def fake_loop(*, coding=True, last_test_ok=True, tools=(("edit_file", True),), stop_reason="finished"):
    return SimpleNamespace(_config=SimpleNamespace(coding=coding, model=SimpleNamespace(name="m1")),
                           last_test_ok=last_test_ok, tool_log=list(tools), stop_reason=stop_reason,
                           prompt_tokens=1000, output_tokens=200, assist=None)


def entry(outcome, seconds, phases=None, failed_attempts_s=0.0, selections=(), profile="full", run_id=None):
    return {"run_id": run_id, "outcome": outcome, "seconds": seconds, "phases": phases or {},
            "failed_attempts_s": failed_attempts_s, "selections": list(selections), "tokens": 100,
            "profile": profile, "amended": ""}


def test_outcomes():
    assert sc.outcome_of(True, True, True) == sc.ACCEPTED
    assert sc.outcome_of(True, False, True) == sc.FAILED            # a change never verified did not deliver
    assert sc.outcome_of(True, True, False) == sc.NO_CHANGE
    assert sc.outcome_of(False, True, True) == sc.FAILED
    assert sc.outcome_of(None, True, True) == sc.INTERRUPTED


def test_cost_per_accepted_change_includes_the_failed_attempts():
    rows = [entry(sc.ACCEPTED, 100, {"generation": 60, "prefill": 10}, failed_attempts_s=20),
            entry(sc.FAILED, 300, {"generation": 200}), entry(sc.ACCEPTED, 50, {"generation": 30}),
            entry(sc.NO_CHANGE, 10), entry(sc.INTERRUPTED, 40)]
    summary = sc.summary(rows)
    assert summary["accepted"] == 2 and summary["failed"] == 1 and summary["interrupted"] == 1
    assert summary["seconds"] == 450 and summary["seconds_per_accepted"] == 225.0
    assert summary["failed_attempt_seconds"] == 320 and summary["interrupted_seconds"] == 40
    assert summary["phase_seconds"]["generation"] == 290 and summary["phase_seconds_per_accepted"]["generation"] == 145
    assert summary["tokens_per_accepted"] == 150


def test_no_accepted_change_has_no_cost_per_change():
    summary = sc.summary([entry(sc.FAILED, 100)])
    assert summary["seconds_per_accepted"] is None and summary["failed_share"] == 1.0


def test_selector_accuracy_only_where_a_valid_candidate_existed():
    picks = [{"valid": 2, "chosen_valid": True}, {"valid": 1, "chosen_valid": False}, {"valid": 0, "chosen_valid": False},
             {"valid": 1, "chosen_valid": None}]
    accuracy = sc.selector_accuracy([entry(sc.ACCEPTED, 1, selections=picks)])
    assert accuracy == {"decisions": 2, "chosen_valid": 1, "accuracy": 0.5, "no_valid_candidate": 1, "undetermined": 1}


def test_turn_entry_from_a_fake_loop():
    ledger = {"seconds": {"generation": 5.0}, "failed_attempts_s": 3.0, "selections": [{"valid": 1}]}
    made = sc.turn_entry(fake_loop(), "finished", ledger, 12.34, "lean", "run-1")
    assert made["outcome"] == sc.ACCEPTED and made["profile"] == "lean" and made["seconds"] == 12.3
    assert made["phases"] == {"generation": 5.0} and made["tokens"] == 1200 and made["model"] == "m1"
    assert sc.turn_entry(fake_loop(coding=False), "finished", ledger, 1, "full", "r") is None
    assert sc.turn_entry(fake_loop(tools=(("read_file", True),)), "finished", None, 1,
                         "full", "r")["outcome"] == sc.NO_CHANGE
    assert sc.turn_entry(fake_loop(last_test_ok=None), "finished", None, 1, "full", "r")["outcome"] == sc.FAILED


def test_an_unverified_change_is_a_failed_attempt_not_interrupted():
    """(merge review 2026-10-29) turn_success() answers None for an unverified turn (the "unverified" outcome merged
    the same day): a turn that changed files with no passing test after its last change must stay a FAILED attempt in
    the cost, as this module's rule says, never INTERRUPTED (outside the numerator); a pass before a later edit is
    not verification either."""
    untested = fake_loop(last_test_ok=None)
    untested.modified_files = ["a.py"]
    assert sc.turn_entry(untested, "finished", None, 1, "full", "r")["outcome"] == sc.FAILED
    stale = fake_loop(last_test_ok=True)
    stale.modified_files, stale.tests_after_last_edit = ["a.py"], False
    assert sc.turn_entry(stale, "finished", None, 1, "full", "r")["outcome"] == sc.FAILED
    tested = fake_loop(last_test_ok=True)
    tested.modified_files, tested.tests_after_last_edit = ["a.py"], True
    assert sc.turn_entry(tested, "finished", None, 1, "full", "r")["outcome"] == sc.ACCEPTED
    assert sc.turn_entry(fake_loop(), "stopped", None, 1, "full", "r")["outcome"] == sc.INTERRUPTED


def services_in(tmp_path):
    return SimpleNamespace(settings=SimpleNamespace(paths=SimpleNamespace(data_dir=str(tmp_path))))


def test_record_amend_and_report_persist(tmp_path):
    sc.forget_stores()
    services = services_in(tmp_path)
    clock = SimpleNamespace(now=10.0)
    tracker = activity.ActivityTracker(lambda event: None, clock=lambda: clock.now)
    activity.install(tracker)
    try:
        tracker.set_phase(activity.WRITING)
        clock.now = 40.0
        recorder = SimpleNamespace(run_id="run-1", part=lambda name: {"profile": "lean"})
        made = sc.record_turn(services, recorder, fake_loop(), "finished")
    finally:
        activity.install(None)
    assert made["seconds"] == 30.0 and made["phases"]["generation"] == 30.0
    sc.forget_stores()                                              # read back from the file
    report = sc.report(services)
    assert report["accepted"] == 1 and report["by_profile"]["lean"]["seconds_per_accepted"] == 30.0
    assert sc.amend_run(services, "run-1", "reverted") is True
    assert sc.amend_run(services, "run-1", "reverted") is False      # once
    sc.forget_stores()
    after = sc.report(services)
    assert after["accepted"] == 0 and after["failed"] == 1 and after["amended"] == 1
    assert (tmp_path / sc.STATS_FILE).is_file()


def test_record_turn_never_raises():
    assert sc.record_turn(None, None, object(), "finished") is None
    assert sc.amend_run(None, "", "x") is False


def test_the_store_keeps_the_last_entries(tmp_path, monkeypatch):
    monkeypatch.setattr(sc, "MAX_ENTRIES", 3)
    store = sc.SolutionCostStore(tmp_path / "s.json")
    for number in range(5):
        store.record(entry(sc.ACCEPTED, number, run_id=str(number)))
    assert [e["run_id"] for e in sc.SolutionCostStore(tmp_path / "s.json").entries()] == ["2", "3", "4"]
