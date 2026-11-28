"""G38: what run_tests tells the model about a Go or Cargo run, on output captured from the two runners' formats."""

from __future__ import annotations

from pathlib import Path

from engine.coding.strategies.test_runner import format_summary, plan_tests
from engine.tools.code.tests import _parsed_summary

CARGO_RED = """\
   Compiling calc v0.1.0 (/tmp/calc)
    Finished test [unoptimized + debuginfo] target(s) in 0.31s
     Running unittests src/lib.rs (target/debug/deps/calc-0123abcd)

running 4 tests
test tests::add ... ok
test tests::div ... FAILED
test tests::mul ... ok
test tests::sub ... ok

failures:

---- tests::div stdout ----
thread 'tests::div' panicked at src/lib.rs:21:9:
assertion `left == right` failed
  left: 1
 right: 2
note: run with `RUST_BACKTRACE=1` environment variable to display a backtrace


failures:
    tests::div

test result: FAILED. 3 passed; 1 failed; 0 ignored; 0 measured; 0 filtered out; finished in 0.00s

error: test failed, to rerun pass `--lib`
"""
CARGO_BUILD = "error[E0308]: mismatched types\n --> src/lib.rs:3:5\n  |\n3 |     \"a\"\n  |     ^^^ expected `i32`\n"
GO_RED_VERBOSE = """\
=== RUN   TestAdd
--- PASS: TestAdd (0.00s)
=== RUN   TestDiv
    calc_test.go:14: Div(4, 2) = 3, want 2
--- FAIL: TestDiv (0.00s)
=== RUN   TestTable
=== RUN   TestTable/zero
=== RUN   TestTable/one
    calc_test.go:30: got 5, want 6
--- FAIL: TestTable (0.00s)
    --- PASS: TestTable/zero (0.00s)
    --- FAIL: TestTable/one (0.00s)
FAIL
FAIL\texample.com/calc\t0.003s
FAIL
"""
GO_RED_PLAIN = """\
--- FAIL: TestDiv (0.00s)
    calc_test.go:14: Div(4, 2) = 3, want 2
FAIL
FAIL\texample.com/calc\t0.003s
FAIL
"""
GO_BUILD = "# example.com/calc [example.com/calc.test]\n./calc.go:3:9: undefined: y\nFAIL\texample.com/calc [build failed]\nFAIL\n"


def test_cargo_counts_the_real_failure_and_keeps_left_and_right():
    summary = _parsed_summary("cargo", 101, CARGO_RED, Path("."))
    assert (summary.passed, summary.failed, summary.errors) == (3, 1, 0)
    text = format_summary(summary)
    assert "3 passed, 1 failed, 0 errors" in text and "left: 1" in text and "right: 2" in text


def test_go_keeps_the_want_lines_with_and_without_verbose():
    summary = _parsed_summary("go", 1, GO_RED_VERBOSE, Path("."))
    assert (summary.passed, summary.failed, summary.errors) == (1, 2, 0)
    text = "\n".join(summary.failures)
    assert "Div(4, 2) = 3, want 2" in text and "got 5, want 6" in text
    plain = _parsed_summary("go", 1, GO_RED_PLAIN, Path("."))
    assert plain.failed == 1 and "want 2" in plain.failures[0]


def test_a_compile_error_shows_the_compiler_output():
    assert "undefined: y" in _parsed_summary("go", 1, GO_BUILD, Path(".")).failures[0]
    summary = _parsed_summary("cargo", 101, CARGO_BUILD, Path("."))
    assert summary.errors == 1 and "expected `i32`" in summary.failures[0]


def test_other_runners_keep_their_own_summary():
    assert _parsed_summary("node", 1, "", Path(".")) is None


def test_the_go_plan_names_the_passing_tests(tmp_path, monkeypatch):
    (tmp_path / "go.mod").write_text("module example.com/calc\n")
    monkeypatch.setattr("engine.coding.strategies.test_runner.shutil.which", lambda name: f"/usr/bin/{name}")
    assert plan_tests(tmp_path, "", "python", tmp_path / "j.xml").command == ["go", "test", "-v", "./..."]
