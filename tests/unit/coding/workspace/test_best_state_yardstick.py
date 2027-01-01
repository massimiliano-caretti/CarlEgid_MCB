"""
The best state of a turn is only restored when it really passes more of the SAME tests than the latest one
(engine/coding/workspace/checkpoints.py BestStateTracker): a newer state with more tests, or one measured by a
broken import, must never be thrown away or preferred by its bare number of failures.
"""

from __future__ import annotations

from types import SimpleNamespace

from engine.agents.loop.progress import ProgressMixin
from engine.coding.workspace.checkpoints import BestStateTracker


def _record(tracker, files, contents, failures, passed, key="run_tests:"):
    for path, text in zip(files, contents):
        if text is not None:
            path.write_text(text)
    return tracker.record(key, failures, passed, files, "run_tests")


def test_a_new_failing_test_does_not_throw_the_work_away(tmp_path):
    module, test = tmp_path / "m.py", tmp_path / "test_new.py"
    tracker = BestStateTracker()
    tracker.record("run_tests:", 0, 5, [], "run_tests")                    # before any edit: 5 passed
    _record(tracker, [module, test], ["v1", "def test_a(): ..."], 1, 6)    # 6 pass, the new one not yet
    assert tracker.candidate("run_tests:") is None


def test_a_new_failing_test_in_a_shell_command_does_not_either(tmp_path):
    module, test = tmp_path / "m.py", tmp_path / "test_new.py"
    tracker = BestStateTracker()
    tracker.record("run_shell:pytest -q", 0, None, [], "pytest -q")        # no counts: only passed / failed
    _record(tracker, [module, test], ["v1", "def test_a(): ..."], 1, None, "run_shell:pytest -q")
    assert tracker.candidate("run_shell:pytest -q") is None


def test_a_broken_import_is_the_worst_state_not_the_best(tmp_path):
    module = tmp_path / "m.py"
    tracker = BestStateTracker()
    _record(tracker, [module], ["import broken"], 1, 0)                    # one collection error, nothing ran
    _record(tracker, [module], ["works"], 2, 18)
    assert tracker.candidate("run_tests:") is None                         # 18 passing: nothing better to go back to
    _record(tracker, [module], ["import broken again"], 1, 0)
    best = tracker.candidate("run_tests:")
    assert best is not None and best.passed == 18 and list(best.files.values()) == [b"works"]


def test_a_run_without_a_result_restores_nothing(tmp_path):
    module = tmp_path / "m.py"
    tracker = BestStateTracker()
    _record(tracker, [module], ["works"], 2, 18)
    _record(tracker, [module], ["slow"], 1, None)                          # timed out: nothing was measured
    assert tracker.candidate("run_tests:") is None
    _record(tracker, [module], ["worse"], 9, 11)
    assert tracker.candidate("run_tests:").passed == 18                    # and the measured best is still known


def test_changed_tests_start_a_new_measure(tmp_path):
    module, test = tmp_path / "m.py", tmp_path / "test_m.py"
    tracker = BestStateTracker()
    _record(tracker, [module, test], ["v1", "old expectation"], 0, 3)
    _record(tracker, [module, test], ["v2", "new expectation"], 2, 1)
    assert tracker.candidate("run_tests:") is None                         # v1 never met the new expectation
    _record(tracker, [module, test], ["v3", "new expectation"], 1, 2)
    _record(tracker, [module, test], ["v4", "new expectation"], 3, 0)
    assert tracker.candidate("run_tests:").passed == 2                     # v3, measured by the same tests


def test_fewer_tests_never_win(tmp_path):
    module = tmp_path / "m.py"
    tracker = BestStateTracker()
    _record(tracker, [module], ["one test file only"], 0, 2)
    _record(tracker, [module], ["all"], 1, 1)
    assert tracker.candidate("run_tests:").passed == 2                     # same tests, one broken since: real
    tracker = BestStateTracker()
    _record(tracker, [module], ["half collected"], 0, 5)
    _record(tracker, [module], ["all collected"], 4, 4)
    assert tracker.candidate("run_tests:") is None                         # 8 tests now, 5 then: not the same measure


def test_restored_files_count_as_an_edit(tmp_path):
    module = tmp_path / "m.py"
    tracker = BestStateTracker()
    _record(tracker, [module], ["good"], 1, 4)
    _record(tracker, [module], ["bad"], 3, 2)
    noted = []

    class Loop(ProgressMixin):
        pass

    loop = Loop.__new__(Loop)
    loop.best_states = tracker
    loop.attempts = SimpleNamespace(reset_key="run_tests:")
    loop.verification = SimpleNamespace(note_edit=noted.append)
    loop.modified_files = [module]
    loop.tests_after_last_edit = True
    loop._services = SimpleNamespace(checkpoints=SimpleNamespace(turn_original=lambda *a: (True, None),
                                                                 save_original=lambda *a: None))
    loop._ctx = SimpleNamespace(conversation_id="c", project_root=tmp_path, services=loop._services)
    loop._trace = SimpleNamespace(event=lambda *a, **k: None)
    import engine.coding.workspace.protected_paths as protected
    original, protected.ensure_writable = protected.ensure_writable, lambda *a, **k: None
    try:
        assert "had 1 failing (the latest run had 3)" in loop._restore_best_state()
    finally:
        protected.ensure_writable = original
    assert module.read_text() == "good" and noted == [module]              # older test results are not fresh any more
    assert loop.tests_after_last_edit is False
