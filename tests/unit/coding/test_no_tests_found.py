"""run_tests on a project with no test yet says so, instead of a failure named "no:" (live 2026-11-20)."""

from engine.coding.strategies.test_runner import TestSummary, format_summary


def test_no_tests_ran_is_not_a_failure_named_no():
    summary = TestSummary("pytest", errors=1, failures=["no tests ran in 0.00s"])
    text = format_summary(summary)
    assert text.startswith("Tests (pytest): NO TESTS FOUND") and "[1]" not in text


def test_a_real_error_is_still_reported():
    summary = TestSummary("pytest", errors=1, failures=["tests/test_a.py::tests.test_a\nImportError: no module x"])
    assert "THERE ARE FAILURES" in format_summary(summary)
    assert "THERE ARE FAILURES" in format_summary(TestSummary("pytest", passed=2, failed=1, failures=["t\nassert 1 == 2"]))
