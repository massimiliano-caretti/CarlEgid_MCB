"""
Test intelligence (engine/coding/verification): impact selection, baseline classification (pre-existing vs
regression), red/green proof of new tests, flaky re-runs, budget skipping, levels, evidence summary, parsers
and the agent-loop hooks. The Python scenarios run real pytest processes on tiny projects in tmp_path.
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from types import SimpleNamespace


from engine.coding.verification import VerificationSession, select_tests
from engine.coding.verification.evidence import EvidenceLog, RunRecord
from engine.coding.verification.frameworks import (parse_cargo, parse_go_json, parse_jest_json, parse_tap,
                                                   parse_unittest)
from engine.coding.verification.history import ProjectHistory
from engine.coding.verification.impact import is_test_file

CALC = "def add(a, b):\n    return a + b\n\n\ndef clamp(x, lo, hi):\n    return x\n"
CALC_FIXED = "def add(a, b):\n    return a + b\n\n\ndef clamp(x, lo, hi):\n    return max(lo, min(x, hi))\n"
TEST_CALC = "from calc import add\n\n\ndef test_add():\n    assert add(2, 3) == 5\n"


def write(root: Path, files: dict[str, str]) -> None:
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)


def make_project(root: Path, extra: dict[str, str] | None = None) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    write(root, {"pytest.ini": "[pytest]\n", "calc.py": CALC, "tests/test_calc.py": TEST_CALC, **(extra or {})})
    return root


def new_session(root: Path, tmp_path: Path, **options) -> VerificationSession:
    options.setdefault("level", "standard")
    return VerificationSession(root, python=sys.executable, store_dir=tmp_path / "store", work_dir=tmp_path / "work",
                               **options)


def edit(session: VerificationSession, root: Path, relative: str, text: str) -> None:
    """What the agent loop does around an edit: snapshot/baseline before, note after."""
    asyncio.run(session.before_edit([root / relative]))
    write(root, {relative: text})
    session.note_edit(root / relative)


def kinds(report) -> dict[str, list[str]]:
    found: dict[str, list[str]] = {}
    for finding in report.findings:
        found.setdefault(finding.kind, []).extend(finding.test_ids or [str(finding.message)])
    return found


# --------------------------------------------------------------------------- #
# Impact selection
# --------------------------------------------------------------------------- #

def test_impact_selection_on_a_synthetic_repo(tmp_path):
    root = tmp_path / "repo"
    write(root, {
        "pkg/__init__.py": "", "pkg/util.py": "def helper():\n    return 1\n",
        "pkg/calc.py": "from pkg.util import helper\n\n\ndef total():\n    return helper()\n",
        "pkg/report.py": "from .calc import total\n",
        "tests/test_calc.py": "from pkg.calc import total\n",
        "tests/test_util.py": "def test_x():\n    pass\n",                       # named after util.py
        "tests/test_report.py": "import pkg.report\n",
        "tests/test_other.py": "def test_y():\n    pass\n",
        "tests/sub/conftest.py": "", "tests/sub/test_deep.py": "def test_z():\n    pass\n",
        "src/math.js": "export const add = (a, b) => a + b\n",
        "src/math.test.js": "import { add } from './math.js'\n",
        "src/app.js": "const m = require('./math')\n",
        "src/app.spec.ts": "import { run } from './app'\n",
        "web/other.test.js": "test('x', () => {})\n",
    })
    selection = select_tests(root, ["pkg/util.py"], "pytest")
    # util.py <- calc.py <- tests/test_calc.py, report.py <- test_report.py (relative import), test_util.py by name
    assert selection.files == ["tests/test_calc.py", "tests/test_report.py", "tests/test_util.py"]
    assert not selection.full and "tests/test_other.py" not in selection.files
    assert select_tests(root, ["tests/test_other.py"], "pytest").files == ["tests/test_other.py"]
    assert select_tests(root, ["tests/sub/conftest.py"], "pytest").files == ["tests/sub/test_deep.py"]
    assert select_tests(root, ["pytest.ini"], "pytest").full
    assert select_tests(root, ["README.md"], "pytest").empty

    js = select_tests(root, ["src/math.js"], "jest")
    assert js.files == ["src/app.spec.ts", "src/math.test.js"]          # named + imported through app.js

    write(root, {"go.mod": "module example.com/m\n", "lib/lib.go": "package lib\n", "lib/lib_test.go": "package lib\n",
                 "api/api.go": 'package api\nimport "example.com/m/lib"\n', "api/api_test.go": "package api\n",
                 "cli/cli.go": "package cli\n"})
    go = select_tests(root, ["lib/lib.go"], "go", "example.com/m")
    assert go.packages == ["./api", "./lib"]

    write(root, {"crates/core/Cargo.toml": '[package]\nname = "core_lib"\nversion = "0.1.0"\n',
                 "crates/core/src/lib.rs": "pub fn f() {}\n"})
    assert select_tests(root, ["crates/core/src/lib.rs"], "cargo").packages == ["core_lib"]
    assert select_tests(root, ["calc.py"], "npm").full                  # cannot select single tests

    assert is_test_file("tests/test_a.py") and is_test_file("a_test.py") and is_test_file("x/a.spec.tsx")
    assert is_test_file("pkg/a_test.go") and is_test_file("tests/integration.rs") and not is_test_file("pkg/a.py")


# --------------------------------------------------------------------------- #
# Baseline: pre-existing vs regression (+ cache)
# --------------------------------------------------------------------------- #

def test_baseline_classifies_pre_existing_and_regressions(tmp_path):
    root = make_project(tmp_path / "proj", {
        "tests/test_clamp.py": "from calc import clamp\n\n\ndef test_clamp():\n    assert clamp(5, 0, 3) == 3\n"})
    session = new_session(root, tmp_path)
    edit(session, root, "calc.py", CALC.replace("return a + b", "return a - b"))      # breaks add
    baseline = session.evidence.records[0]
    assert baseline.source == "baseline" and baseline.full_suite and not baseline.cached
    assert session.evidence.baseline_failures == {"tests/test_clamp.py::test_clamp"}

    report = asyncio.run(session.finalize())
    found = kinds(report)
    assert found["regression"] == ["tests/test_calc.py::test_add"]
    assert found["pre_existing"] == ["tests/test_clamp.py::test_clamp"]
    assert [f.kind for f in report.blocking] == ["regression"]
    assert "assert" in report.of_kind("regression")[0].details               # the failure text reaches the model
    assert session.classify_ids(["tests/test_calc.py::test_add", "tests/test_clamp.py::test_clamp"]) == {
        "tests/test_calc.py::test_add": "regression", "tests/test_clamp.py::test_clamp": "pre_existing"}
    summary = session.evidence.summary()
    assert summary["tests_status"] == "failed" and summary["new_failures"] == ["tests/test_calc.py::test_add"]
    assert asyncio.run(session.finalize()) is report                          # nothing changed: not run again

    # The final runs seed the baseline of the next turn (same content: no test process at its first edit)
    following = new_session(root, tmp_path)
    asyncio.run(following.before_edit([root / "calc.py"]))
    assert [r.cached for r in following.evidence.records] == [True]
    assert following.evidence.baseline_failures == {"tests/test_calc.py::test_add", "tests/test_clamp.py::test_clamp"}
    following.cleanup()

    # Same content again (the edit undone): the baseline comes from the cache, no test process
    write(root, {"calc.py": CALC})
    again = new_session(root, tmp_path)
    asyncio.run(again.before_edit([root / "calc.py"]))
    assert [r.cached for r in again.evidence.records] == [True]
    assert again.evidence.baseline_failures == {"tests/test_clamp.py::test_clamp"}
    again.cleanup()
    session.cleanup()


def test_failure_outside_the_baseline_is_checked_on_the_original_sources(tmp_path):
    # The baseline covered only test_calc.py (the full suite "does not fit"); test_clamp.py fails, it is unchanged:
    # running it on the original sources shows it was already failing
    root = make_project(tmp_path / "proj", {
        "tests/test_clamp.py": "from calc import clamp\n\n\ndef test_clamp():\n    assert clamp(5, 0, 3) == 3\n",
        "helpers.py": "VALUE = 1\n", "tests/test_helpers.py": "import helpers\n\n\ndef test_value():\n    assert helpers.VALUE == 1\n"})
    history = ProjectHistory(tmp_path / "store", root.resolve())
    history.data["full"]["pytest"] = 5000.0
    history.save()
    session = new_session(root, tmp_path)
    edit(session, root, "helpers.py", "VALUE = 1\n# touched\n")
    assert session.evidence.records[0].selection == ["tests/test_helpers.py"]
    edit(session, root, "calc.py", CALC + "\n# comment\n")
    report = asyncio.run(session.finalize())
    found = kinds(report)
    assert found.get("pre_existing") == ["tests/test_clamp.py::test_clamp"] and "regression" not in found
    assert any(r.source == "original_check" and r.in_copy for r in report.records)
    session.cleanup()


# --------------------------------------------------------------------------- #
# Red/green proof
# --------------------------------------------------------------------------- #

def test_red_green_proof_effective_and_ineffective_tests(tmp_path):
    root = make_project(tmp_path / "proj")
    session = new_session(root, tmp_path)
    edit(session, root, "calc.py", CALC_FIXED)
    edit(session, root, "tests/test_calc.py", TEST_CALC.replace("import add", "import add, clamp") +
         "\n\ndef test_clamp():\n    assert clamp(5, 0, 3) == 3\n"           # fails on the old clamp: effective
         "\n\ndef test_add_negative():\n    assert add(-1, -1) == -2\n")     # passes on the old code too
    report = asyncio.run(session.finalize())
    assert report.proofs == [{"effective": ["tests/test_calc.py::test_clamp"],
                              "ineffective": ["tests/test_calc.py::test_add_negative"], "unproven": [],
                              "checked": ["tests/test_calc.py::test_clamp", "tests/test_calc.py::test_add_negative"]}]
    ineffective = report.of_kind("ineffective_test")
    assert len(ineffective) == 1 and ineffective[0].test_ids == ["tests/test_calc.py::test_add_negative"]
    # test_clamp proves the change: the extra test is reported but does not block (lean-9b m01, 2026-11-23)
    assert not ineffective[0].blocking and ineffective[0].severity == "warning"
    assert ineffective[0].files == ["tests/test_calc.py"]
    assert "regression" not in kinds(report)
    red = [r for r in report.records if r.source == "redgreen" and r.in_copy]
    assert red and "tests/test_calc.py::test_clamp" in red[0].failed
    assert not (tmp_path / "work" / "original").exists()                     # the isolated copy is removed
    assert (root / "calc.py").read_text() == CALC_FIXED                      # the real project is untouched
    session.cleanup()


def test_red_green_skips_with_a_reason(tmp_path):
    root = make_project(tmp_path / "proj")
    session = new_session(root, tmp_path)
    edit(session, root, "tests/test_calc.py", TEST_CALC + "\n\ndef test_more():\n    assert add(1, 1) == 2\n")
    report = asyncio.run(session.finalize())
    assert any("only test files changed" in reason for reason in report.skipped)
    assert not report.of_kind("ineffective_test")
    session.cleanup()


# --------------------------------------------------------------------------- #
# Flaky
# --------------------------------------------------------------------------- #

FLAKY_TEST = """from pathlib import Path
import calc


def test_sometimes():
    marker = Path(__file__).with_name("flaky.marker")
    if not marker.exists():
        marker.write_text("x")
        assert False, "first run fails"
"""


def test_flaky_test_is_rerun_and_not_blocking(tmp_path):
    root = make_project(tmp_path / "proj", {"tests/test_flaky.py": FLAKY_TEST})
    session = new_session(root, tmp_path)
    session.snapshot(root / "calc.py")                     # no baseline here: the first run is the flaky one
    session.baseline_state = "skipped"
    write(root, {"calc.py": CALC + "\n# edit\n"})
    session.note_edit(root / "calc.py")
    report = asyncio.run(session.finalize())
    assert kinds(report).get("flaky") == ["tests/test_flaky.py::test_sometimes"]
    assert report.ok and "regression" not in kinds(report)
    assert any(r.source == "flaky_rerun" and r.passed == ["tests/test_flaky.py::test_sometimes"] for r in report.records)
    session.cleanup()


# --------------------------------------------------------------------------- #
# Budget and levels
# --------------------------------------------------------------------------- #

def test_budget_skips_the_full_suite_and_says_so(tmp_path):
    root = make_project(tmp_path / "proj", {"tests/test_other.py": "def test_other():\n    assert True\n"})
    history = ProjectHistory(tmp_path / "store", root.resolve())
    history.data["full"]["pytest"] = 5000.0                                 # measured earlier: far over the budget
    history.save()
    session = new_session(root, tmp_path)
    edit(session, root, "calc.py", CALC_FIXED)
    baseline = session.evidence.records[0]
    assert baseline.source == "baseline" and not baseline.full_suite and baseline.selection == ["tests/test_calc.py"]
    report = asyncio.run(session.finalize())
    skipped = report.of_kind("not_run")
    assert skipped and "full test suite was not run" in skipped[0].details and "5000" in skipped[0].details
    assert not any(r.source == "full" for r in report.records)
    assert report.ok
    session.cleanup()


def test_exhausted_budget_runs_nothing_and_reports_it(tmp_path):
    root = make_project(tmp_path / "proj")
    session = new_session(root, tmp_path, max_seconds=2)                     # below the minimum for one run
    edit(session, root, "calc.py", CALC_FIXED)
    assert session.baseline_state == "skipped" and not session.evidence.records
    report = asyncio.run(session.finalize())
    assert not report.records and any("no time left" in f.details for f in report.of_kind("not_run"))
    session.cleanup()


def test_levels(tmp_path):
    off = new_session(make_project(tmp_path / "off"), tmp_path, level="off")
    edit(off, tmp_path / "off", "calc.py", CALC_FIXED)
    assert asyncio.run(off.finalize()) is None and not off.evidence.records

    root = make_project(tmp_path / "light", {"tests/test_other.py": "def test_other():\n    assert True\n"})
    light = new_session(root, tmp_path, level="light")
    edit(light, root, "calc.py", CALC_FIXED)
    assert not light.evidence.records                                        # light: no baseline
    report = asyncio.run(light.finalize())
    assert {r.source for r in report.records} == {"final"}                   # impact tests only
    assert report.records[0].selection == ["tests/test_calc.py"] and report.ok

    root = make_project(tmp_path / "thorough", {"tests/test_other.py": "def test_other():\n    assert True\n"})
    thorough = new_session(root, tmp_path, level="thorough")
    assert thorough.budget.total == 900
    edit(thorough, root, "calc.py", CALC_FIXED)
    report = asyncio.run(thorough.finalize())
    assert any(r.source == "full" and r.full_suite for r in report.records)  # full suite always
    assert report.ok
    for session in (off, light, thorough):
        session.cleanup()


def test_impact_runs_are_debounced_through_the_loop_hooks(tmp_path):
    from engine.coding.verification.loop_hooks import before_tool_calls, observe, turn_end_gate

    root = make_project(tmp_path / "proj")
    session = new_session(root, tmp_path, level="light")
    notes: list[str] = []
    loop = SimpleNamespace(verification=session, add_note=notes.append, _ctx=SimpleNamespace(code_root=root),
                           tests_after_last_edit=False, last_test_ok=None)
    ok = SimpleNamespace(ok=True, output="ok")

    def step(*calls):
        asyncio.run(before_tool_calls(loop, list(calls)))
        for call in calls:
            if call["name"] == "edit_file":
                write(root, {call["arguments"]["path"]: call["arguments"]["text"]})
            observe(loop, call, ok)

    broken = CALC.replace("return a + b", "return a * b")
    step({"name": "edit_file", "arguments": {"path": "calc.py", "text": broken}})
    step({"name": "edit_file", "arguments": {"path": "calc.py", "text": broken + "\n"}})
    assert not session.evidence.records                                      # still editing: nothing run
    step({"name": "read_file", "arguments": {"path": "calc.py"}})           # the model stopped editing
    assert [r.source for r in session.evidence.records] == ["impact"]
    assert notes and "[regression]" in notes[-1] and "tests/test_calc.py::test_add" in notes[-1]
    step({"name": "read_file", "arguments": {"path": "calc.py"}})
    assert len(session.evidence.records) == 1                                # no new edit: not run again
    step({"name": "edit_file", "arguments": {"path": "calc.py", "text": broken + "\n\n"}})
    shell = {"name": "run_shell", "arguments": {"command": "python -m pytest -q"}}   # the model tests by itself
    asyncio.run(before_tool_calls(loop, [shell]))
    observe(loop, shell, SimpleNamespace(ok=False, output="Exit code: 1\n==== 1 failed, 1 passed in 0.1s ===="))
    assert [r.source for r in session.evidence.records] == ["impact", "shell"]
    assert session.impact_due                                                # shell runs never satisfy the debounce

    # Turn end: blocking regression -> back to the model, at most MAX_FIX_ROUNDS (2) times
    assert asyncio.run(turn_end_gate(loop)) is True and "Problems to fix" in notes[-1]
    assert loop.tests_after_last_edit and loop.last_test_ok is False
    assert asyncio.run(turn_end_gate(loop)) is False                         # no new edit: same verdict, no loop
    step({"name": "edit_file", "arguments": {"path": "calc.py", "text": broken + "#\n"}})
    assert asyncio.run(turn_end_gate(loop)) is True
    step({"name": "edit_file", "arguments": {"path": "calc.py", "text": broken + "##\n"}})
    assert asyncio.run(turn_end_gate(loop)) is False and session.fix_rounds == 2
    session.cleanup()


# --------------------------------------------------------------------------- #
# Evidence
# --------------------------------------------------------------------------- #

def test_evidence_summary():
    log = EvidenceLog()
    assert log.summary()["tests_status"] == "not_run" and log.last_full_run() is None
    log.record(RunRecord("test", "baseline", "pytest", "pytest", full_suite=True, failed=["t::old"], passed=["t::a"]))
    log.baseline_failures = {"t::old"}
    log.generation = 1                                                       # an edit after the baseline
    assert log.summary()["tests_status"] == "not_run"                        # the baseline describes the old code
    log.record(RunRecord("test", "impact", "pytest t", "pytest", selection=["t"], failed=["t::old", "t::a"],
                         edit_generation=1, exit_code=1))
    summary = log.summary()
    assert summary["tests_status"] == "failed" and summary["new_failures"] == ["t::a"]
    log.record(RunRecord("test", "final", "pytest", "pytest", full_suite=True, failed=["t::old"], passed=["t::a"],
                         edit_generation=1, exit_code=1, duration_s=1.5))
    summary = log.summary()
    assert summary["tests_status"] == "only_pre_existing_failures" and summary["pre_existing_failures"] == ["t::old"]
    assert summary["full_suite_after_last_edit"] and log.last_full_run().source == "final"
    assert summary["last_full_run"]["duration_s"] == 1.5
    log.record(RunRecord("lint", "shell", "ruff check .", exit_code=1, edit_generation=1))
    assert log.summary()["lint_status"] == "failed" and log.summary()["build_status"] == "not_run"
    log.generation = 2
    assert log.summary()["tests_status"] == "not_run" and "no test run after the last edit" in log.summary_text()
    record = log.records[1].to_dict()
    assert record["ok"] is False and record["changed_files"] == [] and record["timestamp"]


def test_finding_dicts_are_translatable():
    from engine.coding.verification.findings import regression, uncovered_lines

    data = regression(["a::b"], "boom").to_dict()
    assert data["kind"] == "regression" and data["severity"] == "error" and data["blocking"]
    assert data["message_key"] == "{count} test(s) fail after the changes" and data["message_params"] == {"count": 1}
    lines = uncovered_lines({"calc.py": [5, 6, 7, 10]})
    assert "5-7, 10" in lines.for_model() and lines.to_dict()["lines"] == {"calc.py": [5, 6, 7, 10]}


# --------------------------------------------------------------------------- #
# Parsers and coverage helpers
# --------------------------------------------------------------------------- #

def test_result_parsers(tmp_path):
    tap = ("TAP version 13\n# Subtest: math\n    # Subtest: adds\n    ok 1 - adds\n      ---\n    # Subtest: subtracts\n"
           "    not ok 2 - subtracts\n      ---\n      error: 'Expected 1'\n      ...\n    1..2\nnot ok 1 - math\n"
           "# Subtest: top\nok 2 - top # SKIP\n")
    outcome = parse_tap(tap, tmp_path)
    assert outcome.statuses == {"math > adds": "passed", "math > subtracts": "failed", "top": "skipped"}
    assert "Expected 1" in outcome.failures["math > subtracts"]

    go = "\n".join(json.dumps(e) for e in [
        {"Action": "run", "Package": "example.com/m/lib", "Test": "TestA"},
        {"Action": "output", "Package": "example.com/m/lib", "Test": "TestA", "Output": "lib_test.go:9: want 2\n"},
        {"Action": "fail", "Package": "example.com/m/lib", "Test": "TestA", "Elapsed": 0.01},
        {"Action": "pass", "Package": "example.com/m/lib", "Test": "TestA/sub"},
        {"Action": "pass", "Package": "example.com/m", "Test": "TestRoot"},
        {"Action": "fail", "Package": "example.com/m/lib", "Elapsed": 0.2}])
    outcome = parse_go_json(go, "example.com/m")
    assert outcome.statuses == {"./lib::TestA": "failed", ".::TestRoot": "passed"}
    assert "want 2" in outcome.failures["./lib::TestA"]

    cargo = ("     Running unittests src/lib.rs (target/debug/deps/core_lib-0123abcd)\n\nrunning 2 tests\n"
             "test tests::adds ... ok\ntest tests::subs ... FAILED\n\nfailures:\n\n---- tests::subs stdout ----\n"
             "assertion failed: left == right\n\nfailures:\n    tests::subs\n")
    outcome = parse_cargo(cargo)
    assert outcome.statuses == {"core_lib::tests::adds": "passed", "core_lib::tests::subs": "failed"}
    assert "assertion failed" in outcome.failures["core_lib::tests::subs"]

    unittest_output = ("test_a (tests.test_m.T.test_a) ... ok\ntest_b (tests.test_m.T.test_b) ... FAIL\n"
                       "test_c (tests.test_m.T) ... skipped 'no'\n\n" + "=" * 70 + "\nFAIL: test_b (tests.test_m.T.test_b)\n"
                       + "-" * 70 + "\nTraceback\nAssertionError: 1 != 2\n\n" + "-" * 70 + "\nRan 3 tests\n")
    outcome = parse_unittest(unittest_output)
    assert outcome.statuses == {"tests.test_m.T.test_a": "passed", "tests.test_m.T.test_b": "failed",
                                "tests.test_m.T.test_c": "skipped"}
    assert "AssertionError" in outcome.failures["tests.test_m.T.test_b"]

    report = tmp_path / "jest.json"
    report.write_text(json.dumps({"testResults": [{"name": str(tmp_path / "src/a.test.js"), "startTime": 0, "endTime": 1500,
                                                   "assertionResults": [
                                                       {"fullName": "math adds", "status": "passed"},
                                                       {"fullName": "math subs", "status": "failed",
                                                        "failureMessages": ["Expected 1"]}]}]}))
    outcome = parse_jest_json(report, tmp_path)
    assert outcome.statuses == {"src/a.test.js::math adds": "passed", "src/a.test.js::math subs": "failed"}
    assert outcome.durations == {"src/a.test.js": 1.5}


def test_generic_command_and_unknown_project(tmp_path):
    from engine.coding.verification.frameworks import detect_framework, parse_outcome

    empty = tmp_path / "empty"
    empty.mkdir()
    assert detect_framework(empty, sys.executable) is None
    framework = detect_framework(empty, sys.executable, "make check")
    assert framework.name == "command" and not framework.per_test_ids
    outcome = parse_outcome(framework, 2, "error: boom", None, empty)
    assert outcome.statuses == {"command::make check": "failed"} and "boom" in outcome.failures["command::make check"]

    session = new_session(empty, tmp_path)
    write(empty, {"main.py": "print(1)\n"})
    session.note_edit(empty / "main.py")
    report = asyncio.run(session.finalize())
    assert [f.kind for f in report.findings] == ["not_run"] and "no test framework" in report.findings[0].details
    session.cleanup()


def test_changed_lines_coverage_helpers(tmp_path):
    from engine.coding.verification.coverage import changed_lines, uncovered_changed_lines

    assert changed_lines("a\nb\nc\n", "a\nB\nc\nd\n") == [2, 4]
    assert changed_lines(None, "x\ny\n") == [1, 2]
    report = tmp_path / "coverage.json"
    report.write_text(json.dumps({"files": {"calc.py": {"executed_lines": [1, 2, 5], "missing_lines": [6, 7]}}}))
    write(tmp_path, {"new.py": "def f():\n    return 1\n"})
    uncovered = uncovered_changed_lines("coverage.py", report, tmp_path, {"calc.py": [2, 6], "new.py": [1, 2]})
    assert uncovered == {"calc.py": [6], "new.py": [1, 2]}                 # new.py never imported by a test
    istanbul = tmp_path / "coverage-final.json"
    istanbul.write_text(json.dumps({str(tmp_path / "src/a.js"): {
        "path": str(tmp_path / "src/a.js"), "statementMap": {"0": {"start": {"line": 1}, "end": {"line": 1}},
                                                             "1": {"start": {"line": 3}, "end": {"line": 4}}},
        "s": {"0": 2, "1": 0}}}))
    assert uncovered_changed_lines("c8", istanbul, tmp_path, {"src/a.js": [1, 4]}) == {"src/a.js": [4]}


def test_run_tests_tool_records_per_test_evidence(services, tmp_path):
    from engine.coding.verification.loop_hooks import register
    from engine.tools.framework.base import ToolContext
    from engine.tools.code.tests import RunTestsTool

    async def emit(event):
        pass

    root = make_project(tmp_path / "proj", {
        "tests/test_clamp.py": "from calc import clamp\n\n\ndef test_clamp():\n    assert clamp(5, 0, 3) == 3\n"})
    conversation = services.conversations.create_conversation()
    context = ToolContext(conversation_id=conversation["id"], model_name="m", services=services, emit=emit,
                          project_root=root)
    session = new_session(root, tmp_path)
    session.evidence.baseline_failures = {"tests/test_clamp.py::test_clamp"}
    register(services, conversation["id"], session)
    result = asyncio.run(RunTestsTool().run({}, context))
    record = result.test_record
    assert not result.ok and "1 failed" in result.output
    assert record.failed == ["tests/test_clamp.py::test_clamp"] and record.passed == ["tests/test_calc.py::test_add"]
    assert record.full_suite and "already failing BEFORE your changes" in result.output
    register(services, conversation["id"], None)
