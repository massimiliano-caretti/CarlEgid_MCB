"""
interface/js/utils/tool_step_text.js: what the collapsed row of a tool step says (lines, test outcome, the error line,
what the step does, its duration), from the call and its output alone, with no model call.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tests.interface.test_review_interface import needs_node, run_node  # noqa: E402

LOAD = 'await import("__JS__/utils/tool_step_text.js"); const T = globalThis.CarlEgidToolStepText;\n'


def node(expression: str):
    return run_node(LOAD + f"console.log(JSON.stringify({expression}));")


@needs_node
def test_lines_and_the_exit_header():
    out = node('[T.countLines(""), T.countLines("a"), T.countLines("a\\nb\\n"), T.countLines("a\\n\\nb"),'
               ' T.resultBody("Exit code: 2\\n--- output ---\\nboom\\n")]')
    assert out == [0, 1, 2, 3, {"body": "boom\n", "exit": 2}]


@needs_node
def test_test_counts_of_every_runner():
    cases = {
        "own": "Tests (pytest): THERE ARE FAILURES - 10 passed, 1 failed, 0 errors, 0 skipped",
        "pytest_q": "....F\n1 failed, 10 passed, 1852 deselected, 1 error in 32.54s",
        "pytest": "==== 3 passed, 1 warning in 0.12s ====",
        "jest": "Tests:       1 failed, 10 passed, 11 total",
        "vitest": " Tests  2 failed | 8 passed (10)",
        "cargo": "test result: ok. 4 passed; 0 failed; 0 ignored\ntest result: FAILED. 1 passed; 2 failed; 0 ignored",
        "none": "hello world",
    }
    out = node("Object.fromEntries(Object.entries(%s).map(([k, v]) => [k, T.testCounts(v)]))" % json.dumps(cases))
    assert out["own"] == {"passed": 10, "failed": 1, "errors": 0}
    assert out["pytest_q"] == {"passed": 10, "failed": 1, "errors": 1}
    assert out["pytest"] == {"passed": 3, "failed": 0, "errors": 0}
    assert out["jest"] == {"passed": 10, "failed": 1, "errors": 0}
    assert out["vitest"] == {"passed": 8, "failed": 2, "errors": 0}
    assert out["cargo"] == {"passed": 5, "failed": 2, "errors": 0}
    assert out["none"] is None


@needs_node
def test_outcome_badges():
    out = node('[T.outcomeBadge("run_shell", "Exit code: 1\\n--- output ---\\n1 failed, 2 passed in 1.0s", false),'
               ' T.outcomeBadge("run_tests", "Tests (pytest): ALL PASSED - 28 passed, 0 failed, 0 errors, 0 skipped", true),'
               ' T.outcomeBadge("run_shell", "Exit code: 127\\n--- output ---\\nnope: command not found", false),'
               ' T.outcomeBadge("run_shell", "Exit code: 0\\n--- output ---\\nok", true),'
               ' T.outcomeBadge("read_file", "1 failed in 2s", true),'
               ' T.outcomeBadge("run_shell", "the command timed out after 300 s", false)]')
    assert out[0] == {"tone": "danger", "template": "Tests failed", "params": None}
    assert out[1] == {"tone": "ok", "template": "{count} tests passed", "params": {"count": 28}}
    assert out[2] == {"tone": "danger", "template": "Exit code {code}", "params": {"code": 127}}
    assert out[3] is None and out[4] is None                      # success, and a file that only mentions tests
    assert out[5]["template"] == "Timed out"


@needs_node
def test_the_failure_line_names_the_error():
    out = node('[T.failureLine("Traceback (most recent call last):\\n  File \\"x\\", line 6\\nAssertionError\\n1 failed, 10 passed in 3s"),'
               ' T.failureLine("E   assert 1 == 2\\nE   AssertionError: values differ"),'
               ' T.failureLine("error[E0308]: mismatched types\\n --> src/main.rs:3:5"),'
               ' T.failureLine("all good")]')
    assert out == ["AssertionError", "AssertionError: values differ", "error[E0308]: mismatched types", ""]


@needs_node
def test_what_a_step_does():
    calls = [
        ["run_shell", {"command": "cd /x && timeout 600 uv run pytest -q tests/unit/authoring/test_a.py -k final"}],
        ["run_shell", {"command": "python3 - <<'EOF'\nprint(1)\nEOF"}],
        ["run_shell", {"command": "git -C repo diff --stat"}],
        ["run_shell", {"command": "rg -n \"unknown_keys\" engine"}],
        ["run_shell", {"command": "sed -n 120,180p engine/core/settings/loading.py"}],
        ["run_shell", {"command": "npm run build"}],
        ["run_shell", {"command": "ls -la src"}],
        ["run_shell", {"command": "frobnicate --all"}],
        ["read_file", {"path": "engine/core/x.py", "offset": 10, "limit": 20}],
        ["edit_file", {"path": "src/calc.py", "old_text": "a", "new_text": "b"}],
        ["run_tests", {}],
    ]
    out = node("%s.map(([n, a]) => T.describeStep(n, a))" % json.dumps(calls))
    assert out[0] == {"template": "Run the tests in {target}", "params": {"target": "tests/unit/authoring/test_a.py"}}
    assert out[1] == {"template": "Run an inline {language} script", "params": {"language": "python"}}
    assert out[2] == {"template": "Git: {action}", "params": {"action": "diff"}}
    assert out[3] == {"template": "Search for {pattern}", "params": {"pattern": '"unknown_keys"'}}
    assert out[4] == {"template": "Read {file}", "params": {"file": "loading.py"}}
    assert out[5] == {"template": "Run the {script} script", "params": {"script": "build"}}
    assert out[6] == {"template": "List {path}", "params": {"path": "src"}}
    assert out[7] is None                                         # unknown program: the generic label stays
    assert out[8] == {"template": "Read {file}, lines {from}-{to}", "params": {"file": "x.py", "from": 10, "to": 29}}
    assert out[9] == {"template": "Edit {file}", "params": {"file": "calc.py"}}
    assert out[10] == {"template": "Run the tests", "params": None}


@needs_node
def test_durations():
    assert node("[T.formatStepDuration(420), T.formatStepDuration(12400), T.formatStepDuration(258000), T.formatStepDuration(3720000)]") \
        == ["0.4 s", "12 s", "4 min 18 s", "1 h 02 min"]


@needs_node
def test_a_command_moved_to_the_background_is_recognised():
    out = node('[T.backgroundRun("Running in the background as bg-0f9e1a (PID 77): still running.\\nLog: x"),'
               ' T.backgroundRun("Exit code: 0\\n--- output ---\\nRunning in the background as bg-1 (PID 2)"),'
               ' T.backgroundRun(null)]')
    assert out == [{"name": "bg-0f9e1a", "pid": 77}, None, None]
