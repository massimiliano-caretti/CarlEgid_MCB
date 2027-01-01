"""The model's own `node --test`, `npm test` and `go test` in the shell are evidence, and a run of no test is not (2026-12-26)."""

from __future__ import annotations

import pytest

from engine.coding.verification.loop_hooks import shell_record
from engine.coding.verification.run_counts import declares_no_tests, failing_names, run_counts

TOTALS = "{m} tests 3\n{m} suites 0\n{m} pass {p}\n{m} fail {f}\n{m} cancelled {c}\n{m} skipped 1\n{m} todo 0\n{m} duration_ms 9.1\n"
TAP_RED = ("TAP version 13\n# Subtest: adds\nnot ok 1 - adds\n  ---\n  location: '/p/a.test.js:3:1'\n"
           "  failureType: 'testCodeFailure'\n  ...\n# Subtest: group\n    # Subtest: inner\n    not ok 1 - inner\n      ---\n"
           "      failureType: 'testCodeFailure'\n      ...\n    1..1\nnot ok 2 - group\n  ---\n"
           "  failureType: 'subtestsFailed'\n  ...\n1..2\n")
SPEC_RED = ("✖ adds (0.9ms)\n✖ failing tests:\n\ntest at a.test.js:3:1\n✖ adds (0.9ms)\n  AssertionError: 1 == 2\n\n"
            "test at a.test.js:9:1\n✖ group (1.6ms)\n  '1 subtest failed'\n")
GREEN_FILE = "TAP version 13\n# Subtest: a.test.js\nok 1 - a.test.js\n  ---\n  type: 'test'\n  ...\n1..1\n"


@pytest.mark.parametrize("mark", ["#", "ℹ"])
def test_node_totals(mark):
    assert run_counts(TOTALS.format(m=mark, p=2, f=1, c=1)) == {"passed": 2, "failed": 1, "errors": 1, "skipped": 1}


def test_node_failing_names_leave_the_groups_out():
    assert failing_names(TAP_RED) == ["adds", "inner"]
    assert failing_names(SPEC_RED) == ["adds"]


def test_a_green_node_run_in_the_shell_is_evidence():
    record = shell_record("npm test", 0, TOTALS.format(m="ℹ", p=2, f=0, c=0))
    assert record.ok and record.executed == 2 and not record.no_tests


def test_a_node_filter_that_matches_nothing_is_not():
    output = GREEN_FILE + TOTALS.format(m="#", p=1, f=0, c=0)
    assert shell_record("node --test --test-name-pattern=nope a.test.js", 0, output) is None
    assert shell_record("node --test a.test.js", 0, output).ok              # a plain script: the file is the test


def test_go_without_verbose():
    record = shell_record("go test ./...", 0, "ok  \tex.com/a\t0.006s\nok  \tex.com/b\t(cached)\n")
    assert record.ok and not record.no_tests
    nothing = "ok  \tex.com/a\t0.005s [no tests to run]\n"
    assert shell_record("go test ./a -run Nope", 0, nothing) is None and declares_no_tests(nothing)
    assert not declares_no_tests("ok  \tex.com/a\t0.006s\n?   \tex.com/b\t[no test files]\n")


def test_pytest_collection_errors_alone_are_counted():
    assert run_counts("ERROR test_bad.py\n1 error in 0.52s\n")["errors"] == 1
