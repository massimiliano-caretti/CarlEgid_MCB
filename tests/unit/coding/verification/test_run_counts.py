"""
One definition of "no test evidence" (engine/coding/verification/run_counts.py; audit 2026-10-29, I220 P0 b, d):

  - the Arena's raw-command parser (arena_runner/scoring.py parse_test_counts) gives (0, 0, 0), no evidence, for a run
    that says it executed no test (pytest, unittest, jest, mocha, go, cargo), as the evidence log's no_tests does,
    instead of the one synthetic pass it used to give with exit code 0;
  - a command without any count: exit code 0 is an uncounted success (0, 0, 0 plus uncounted, E001: no invented
    pass), a failing exit one failure; a go run where another package printed "ok" is not "empty";
  - the compaction's tool outcome (task_state_compactor._outcome) reads the counts: any failed / errored test is a
    failure, for the run_tests, pytest, jest, go, cargo and unittest summaries; a lookup tool's text is not read.
"""

from __future__ import annotations

import pytest

from engine.agents.loop.task_state_compactor import _outcome, tool_log_lines
from engine.agents.specialists.arena_runner.scoring import parse_test_counts, parse_test_outcome
from engine.coding.verification.evidence import RunRecord
from engine.coding.verification.run_counts import declares_no_tests, no_test_evidence, run_counts

NO_TESTS = [
    "0 tests collected",
    "============================= test session starts ==============================\ncollected 0 items\n\n"
    "============================ no tests ran in 0.01s =============================",
    "----------------------------------------------------------------------\nRan 0 tests in 0.000s\n\nNO TESTS RAN",
    "\n  0 passing (2ms)\n",
    "?   \texample.com/pkg\t[no test files]",
    "running 0 tests\n\ntest result: ok. 0 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out",
    "No tests found, exiting with code 0",
    "Tests:       0 total",
    "===== 2 skipped in 0.04s =====",
]


@pytest.mark.parametrize("output", NO_TESTS)
def test_a_run_without_tests_is_no_evidence_in_the_arena(output):
    assert parse_test_counts(output, 0) == (0, 0, 0)
    assert parse_test_counts(output) == (0, 0, 0)


def test_the_probe_agrees_with_the_evidence_log():
    empty = RunRecord(kind="test", source="shell", command="synthetic test command", framework="generic",
                      exit_code=0, counts={"passed": 0, "failed": 0, "errors": 0})
    assert empty.no_tests is True
    assert parse_test_counts("0 tests collected", 0) == (0, 0, 0)          # was (1, 0, 0)


def test_unknown_counts_keep_the_exit_code():
    assert parse_test_outcome("all good", 0) == (0, 0, 0, True)            # succeeded, count unknown: no pass invented
    assert parse_test_outcome("all good") == (0, 0, 0, False)              # no exit code: nothing known
    assert parse_test_outcome("0 tests collected", 0) == (0, 0, 0, False)  # no test ran is not "uncounted"
    assert parse_test_counts("boom", 1) == (0, 1, 0)
    assert parse_test_counts("0 tests collected", 2) == (0, 1, 0)          # a failing exit is not "empty"
    assert parse_test_counts("collected 0 items", 5) == (0, 0, 0)          # pytest's 5
    mixed = "ok  \texample.com/a\t0.12s\n?   \texample.com/b\t[no test files]"
    assert not declares_no_tests(mixed) and parse_test_outcome(mixed, 0) == (0, 0, 0, True)


def test_counts_win_over_a_declaration():
    cargo = ("running 3 tests\ntest result: ok. 3 passed; 0 failed; 0 ignored\n\n"
             "running 0 tests\ntest result: ok. 0 passed; 0 failed; 0 ignored\n")
    assert parse_test_counts(cargo, 0) == (3, 0, 0)
    assert parse_test_counts("===== 3 passed, 1 failed in 0.2s =====", 1) == (3, 1, 0)
    assert parse_test_counts("3 passed, 1 failed, 0 errors") == (3, 1, 0)
    assert parse_test_counts("Tests:       1 failed, 2 passed, 3 total", 1) == (2, 1, 0)
    assert parse_test_counts("  4 passing (10ms)\n  1 failing\n", 1) == (4, 1, 0)
    assert parse_test_counts("--- PASS: TestA (0.00s)\n--- FAIL: TestB (0.00s)\nFAIL\tpkg", 1) == (1, 1, 0)


def test_the_shared_rule():
    assert no_test_evidence(0, 5, "pytest") and not no_test_evidence(0, 5, "jest")
    assert no_test_evidence(0, 0, "go") and not no_test_evidence(0, 0, "generic")
    assert no_test_evidence(0, 0, counted=True) and no_test_evidence(0, None, declared=True)
    assert not no_test_evidence(0, 1, counted=True) and not no_test_evidence(2, 0, counted=True)
    assert no_test_evidence(0, 1, skipped=True)                            # only skips: as before
    assert run_counts("nothing here") == {}


FAILING = [
    "1 passed, 1 failed, 0 errors",
    "3 passed, 0 failed, 2 errors",
    "========= 1 failed, 4 passed in 0.31s =========",
    "Tests:       1 failed, 2 passed, 3 total",
    "--- FAIL: TestParse (0.00s)\nFAIL\texample.com/pkg\t0.01s",
    "test result: FAILED. 2 passed; 1 failed; 0 ignored; 0 measured",
    "Ran 4 tests in 0.010s\n\nFAILED (failures=1)",
]


@pytest.mark.parametrize("output", FAILING)
def test_compaction_reads_failed_counts(output):
    assert _outcome(output).startswith("FAILED")


@pytest.mark.parametrize("output", ["3 passed, 0 failed, 0 errors", "===== 5 passed in 0.1s =====",
                                    "Ran 4 tests in 0.010s\n\nOK", "test result: ok. 2 passed; 0 failed; 0 ignored"])
def test_compaction_passing_counts_stay_ok(output):
    assert _outcome(output) == "ok"


def test_compaction_does_not_read_a_file_as_a_test_run():
    assert _outcome("1 passed, 1 failed, 0 errors", "read_file") == "ok"
    messages = [{"role": "assistant", "tool_calls": [{"function": {"name": "read_file", "arguments": {"path": "a.md"}}},
                                                     {"function": {"name": "run_tests", "arguments": {}}}]},
                {"role": "tool", "content": "notes: 1 passed, 1 failed, 0 errors"},
                {"role": "tool", "content": "1 passed, 1 failed, 0 errors"}]
    lines = tool_log_lines(messages)
    assert lines[0].endswith("-> ok") and "FAILED" in lines[1]
