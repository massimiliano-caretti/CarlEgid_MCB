"""Alternating test results trigger a strategy reset (live 2026-11-20, FACE_TAG: 3 -> 8 -> 3 -> 8 failing)."""

from __future__ import annotations

from types import SimpleNamespace

from engine.agents.strategy.attempts import AttemptsLog

A = "Tests (pytest): THERE ARE FAILURES - 16 passed, 3 failed, 0 errors, 0 skipped\n\n[1] tests/t.py::test_best_match\nAssertionError"
B = "Tests (pytest): THERE ARE FAILURES - 11 passed, 8 failed, 0 errors, 0 skipped\n\n[1] tests/t.py::test_add_person\nAttributeError"


def _edit(log, n):
    log.observe({"name": "edit_file", "arguments": {"path": "types.py", "old_text": f"x{n}", "new_text": f"y{n}"}},
                SimpleNamespace(ok=True, output="File edited", changed_files=None, edit_texts=None))


def _run(log, output):
    log.observe({"name": "run_tests", "arguments": {}}, SimpleNamespace(ok=False, output=output))


def test_a_b_a_b_triggers_and_a_return_is_not_progress():
    log = AttemptsLog()
    _run(log, A)
    _edit(log, 0)
    _run(log, B)
    log.resets_without_progress = 1                     # a reset already happened: a return to 3 must not clear it
    _edit(log, 1)
    _run(log, A)                                        # back to 3 failing: the best already reached, no progress
    assert not log.triggered and log.resets_without_progress == 1
    _edit(log, 2)
    _run(log, B)                                        # the second return: alternation
    assert log.triggered and "keep alternating" in log._trigger


def test_steady_improvement_never_triggers():
    log = AttemptsLog()
    outputs = [A.replace("3 failed", f"{k} failed").replace("test_best_match", f"test_{k}") for k in (5, 4, 3, 2, 1)]
    _run(log, outputs[0])
    for n, output in enumerate(outputs[1:]):
        _edit(log, n)
        _run(log, output)
    assert not log.triggered
