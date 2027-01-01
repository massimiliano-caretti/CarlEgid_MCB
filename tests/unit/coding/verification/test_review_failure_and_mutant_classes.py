"""
- A missing file inside an assertion is an assertion failure; outside one (a fixture, the setup) it stays an
  environment problem, as do the other environment failures.
- A mutant whose tests time out counts as killed, and the timeouts are shown apart (card data, text for the model).
"""

from __future__ import annotations

from engine.coding.verification.failure_classes import ASSERTION, ENVIRONMENT, OWN_TEST, classify_failure
from engine.coding.verification.mutation import KILLED, SURVIVED, TIMEOUT, Mutant, MutationReport

ASSERT_MESSAGE = """tests/test_io.py:12: in test_report
    assert "FileNotFoundError" not in output
E   AssertionError: assert 'FileNotFoundError' not in 'FileNotFoundError: [Errno 2] No such file or directory: x'
"""
RAISED_IN_ASSERT = """    def test_load():
>       assert load("data/config.json") == {"a": 1}
src/app.py:4: in load
    with open(path) as handle:
E   FileNotFoundError: [Errno 2] No such file or directory: 'data/config.json'
"""
DID_NOT_RAISE = "E   Failed: DID NOT RAISE <class 'FileNotFoundError'>\n"
FIXTURE = """    @pytest.fixture
    def data():
>       return open("/srv/data.csv").read()
E   FileNotFoundError: [Errno 2] No such file or directory: '/srv/data.csv'
"""


def test_missing_file_inside_an_assertion_is_an_assertion():
    assert classify_failure(ASSERT_MESSAGE).kind == ASSERTION
    assert classify_failure(RAISED_IN_ASSERT).kind == ASSERTION
    assert classify_failure(DID_NOT_RAISE).kind == ASSERTION


def test_missing_file_in_a_test_written_this_turn_is_an_assertion_of_that_test():
    text = ('Traceback (most recent call last):\n  File "tests/test_io.py", line 12, in test_report\n'
            '    assert "FileNotFoundError" not in output\nAssertionError\n')
    assert classify_failure(text, changed_tests={"tests/test_io.py"}).kind == OWN_TEST


def test_missing_file_outside_an_assertion_stays_environment():
    result = classify_failure(FIXTURE)
    assert result.kind == ENVIRONMENT and result.detail == "FileNotFoundError"


def test_other_environment_problems_stay_environment_even_in_an_assertion():
    text = "E   AssertionError: assert False\nConnectionRefusedError: [Errno 111] Connection refused\n"
    assert classify_failure(text).kind == ENVIRONMENT
    text = "E   AssertionError\nFileNotFoundError ... PermissionError: [Errno 13] Permission denied"
    assert classify_failure(text).kind == ENVIRONMENT


def mutant(status: str, line: int) -> Mutant:
    return Mutant("src/calc.py", line, "comparison", "`a < b` -> `a <= b`", status=status)


def test_timeouts_count_as_killed_and_are_shown_apart():
    report = MutationReport([mutant(KILLED, 1), mutant(TIMEOUT, 2), mutant(SURVIVED, 3)], tests=["tests/test_calc.py"])
    assert len(report.killed) == 2 and report.timeouts == 1
    assert report.score == 2 / 3
    data = report.to_dict()
    assert data["killed"] == 2 and data["timeouts"] == 1
    text = report.text_for_model()
    assert "2 of 3 mutants caught" in text and "1 of the caught mutant(s) made the tests time out" in text


def test_text_unchanged_without_timeouts():
    report = MutationReport([mutant(KILLED, 1), mutant(SURVIVED, 3)], tests=["tests/test_calc.py"])
    assert report.timeouts == 0 and "time out" not in report.text_for_model()
