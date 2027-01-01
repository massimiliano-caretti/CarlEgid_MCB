"""What a failing pytest test printed reaches the model under that test (test_runner.add_captured), bounded."""

import subprocess
import sys

from engine.coding.strategies.test_runner import (CAPTURED_LABEL, MAX_CAPTURED_CHARS, TestSummary, add_captured,
                                                   format_summary, plan_tests, summarize_junit)

SOURCE = '''
import sys
import pytest

def f(x):
    print("DEBUG x =", x)
    return x

class TestCart:
    def test_total(self):
        assert f(1) == 2

@pytest.mark.parametrize("v", [3, 4])
def test_p(v):
    assert f(v) == 9

def test_err():
    sys.stderr.write("from stderr\\n")
    raise ValueError("no")

def test_fine():
    print("quiet")

def test_silent():
    assert 0
'''


def test_the_prints_of_a_failing_test_are_under_it(tmp_path):
    (tmp_path / "test_x.py").write_text(SOURCE)
    plan = plan_tests(tmp_path, "", sys.executable, tmp_path / "junit.xml")
    output = subprocess.run(plan.command, cwd=tmp_path, capture_output=True, text=True).stdout
    summary = summarize_junit(tmp_path / "junit.xml", tmp_path)
    add_captured(summary, output)
    blocks = {block.split("\n", 1)[0].split("::", 1)[1]: block for block in summary.failures}
    assert "DEBUG x = 1" in blocks["TestCart::test_total"] and "DEBUG x = 3" in blocks["test_p[3]"]
    assert "DEBUG x = 4" in blocks["test_p[4]"] and "from stderr" in blocks["test_err"]
    assert CAPTURED_LABEL not in blocks["test_silent"]
    assert "quiet" not in format_summary(summary)


def test_a_long_print_is_cut_and_one_error_is_still_shown_once():
    failures = [f"t.py::test_{n}\nE   TypeError: same" for n in range(3)]
    output = "".join(f"____ test_{n} ____\nE   TypeError: same\n---- Captured stdout call ----\n" + f"line {n}\n" * 900
                     for n in range(3)) + "=========== short test summary info ===========\n"
    summary = TestSummary("pytest", failed=3, failures=failures)
    add_captured(summary, output)
    assert sum(len(text) for text in summary.failures) < MAX_CAPTURED_CHARS + 700
    text = format_summary(summary)
    assert text.count("TypeError: same") == 1 and "[3] t.py::test_2" in text
