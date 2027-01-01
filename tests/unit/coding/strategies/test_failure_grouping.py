"""Identical failures are printed once, and each message once (coding audit G36)."""

from engine.coding.strategies.test_runner import TestSummary, _essential, format_summary, grouped_failures


def test_same_error_is_one_entry_naming_every_test():
    failures = [f"t::case_{i}\nsrc/a.py:{10 + i}\nE TypeError: bad" for i in range(3)] + ["t::other\nE ValueError: no"]
    groups = grouped_failures(failures)
    assert [len(group) for group in groups] == [3, 1] and groups[1][0].startswith("t::other")
    summary = TestSummary("pytest", failed=4, failures=failures)
    text = format_summary(summary)
    # every failure keeps its own number: evidence_port.py counts the "[n] name" lines
    assert text.count("TypeError") == 1 and "[1] t::case_0" in text and "[3] t::case_2" in text and "[4] t::other" in text


def test_a_message_is_not_repeated():
    assert _essential("AssertionError: x\nE AssertionError: x\nE assert 1 == 2").count("AssertionError") == 1
