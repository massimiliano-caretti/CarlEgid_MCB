"""
Introduced test failures BY NAME (owner decision 2026-10-29, I220): an attempt that fixes one old failure and breaks a
different test is not eligible, even though its failing count went down. The runners' outputs give the names
(engine/coding/verification/run_counts.py failing_names, result_failing_names), the arena / best-of-N / tree search
(arena.eligibility_problem), the agentless selector (agentless_checks.select) and try_candidates compare them with
the baseline run; when either side has no names the count rule decides exactly as before.
"""

from __future__ import annotations

import asyncio
import time
from types import SimpleNamespace

import pytest

from engine.coding.strategies.arena import (
    ArenaRecord, AttemptResult, eligibility_problem, introduced_failures, introduced_tests, score_attempt,
)
from engine.coding.verification.run_counts import MAX_FAILING_NAMES, failing_names, result_failing_names

# --------------------------------------------------------------------------- #
# The parser: names per runner
# --------------------------------------------------------------------------- #

PYTEST = """..F.E
=================================== FAILURES ===================================
___________________________ test_total[2-4] ___________________________
E   assert 5 == 4
=========================== short test summary info ============================
FAILED tests/test_cart.py::test_total[2-4] - assert 5 == 4
FAILED tests/test_cart.py::TestCart::test_empty
ERROR tests/test_db.py::test_connect - ConnectionError: refused
ERROR tests/test_broken.py - ImportError: cannot import name 'x'
==== 2 failed, 2 passed, 2 errors in 0.12s ===="""


@pytest.mark.parametrize("output, expected", [
    (PYTEST, ["tests/test_cart.py::test_total[2-4]", "tests/test_cart.py::TestCart::test_empty",
              "tests/test_db.py::test_connect", "tests/test_broken.py"]),
    # verbose lines (the same id twice is one name), a parameter with spaces and " - " inside its brackets
    ("tests/a.py::test_x[a b] FAILED                     [ 50%]\ntests/a.py::test_y PASSED\n"
     "FAILED tests/a.py::test_x[a b] - AssertionError\nFAILED tests/a.py::test_z[x - y] - boom\n1 failed",
     ["tests/a.py::test_x[a b]", "tests/a.py::test_z[x - y]"]),
    # unittest: old and 3.11+ headers, a subtest; its "FAILED (failures=2)" is not a name
    ("FAIL: test_a (pkg.mod.Case)\n---\nERROR: test_b (pkg.mod.Case.test_b)\nFAIL: test_c (pkg.mod.Case.test_c) (i=1)\n"
     "Ran 4 tests in 0.01s\n\nFAILED (failures=2, errors=1)",
     ["pkg.mod.Case.test_a", "pkg.mod.Case.test_b", "pkg.mod.Case.test_c (i=1)"]),
    ("=== RUN   TestSum\n--- FAIL: TestSum (0.00s)\n    --- FAIL: TestSum/negative (0.00s)\n--- PASS: TestMul (0.00s)\n"
     "FAIL\nFAIL\texample.com/m\t0.01s", ["TestSum", "TestSum/negative"]),
    ("running 3 tests\ntest tests::ok ... ok\ntest tests::sum ... FAILED\ntest it::edge ... FAILED\n\nfailures:\n"
     "    tests::sum\n\ntest result: FAILED. 1 passed; 2 failed; 0 ignored", ["tests::sum", "it::edge"]),
    ("FAIL src/cart.test.js\n  ● Cart › adds an item\n\n    expect(received)\n  ● Console\n\n    console.log x\n"
     "  ● Cart › adds an item\nTests:       1 failed, 3 passed, 4 total", ["Cart › adds an item"]),
    (" FAIL  src/cart.test.ts > Cart > adds an item\nAssertionError: expected 5\n Test Files  1 failed (1)\n"
     "      Tests  1 failed | 3 passed (4)", ["src/cart.test.ts > Cart > adds an item"]),
    ("  Array\n    1) should index\n\n  2 passing (5ms)\n  2 failing\n\n  1) Array\n       #indexOf()\n"
     "         should return -1:\n     AssertionError: expected 0\n\n  2) plain test:\n     Error: boom\n",
     ["Array #indexOf() should return -1", "plain test"]),
])
def test_failing_names_per_runner(output, expected):
    assert failing_names(output) == expected


def test_no_names_and_no_failures():
    assert failing_names("3 failed in 0.1s") is None                       # counts without names: unknown
    assert failing_names("") is None and failing_names("all good") is None
    assert failing_names("FAILED tests/a.py::test_x - boom", failing=0) == []   # a green run names nothing


def test_result_failing_names_prefers_the_evidence_record():
    record = SimpleNamespace(failing=lambda: ["tests/a.py::test_x", "tests/a.py::test_x", "[run]::pytest"])
    assert result_failing_names(SimpleNamespace(output="", test_record=record), 1) == ["tests/a.py::test_x"]
    text = SimpleNamespace(output="FAILED tests/a.py::test_y - x", test_record=None)
    assert result_failing_names(text, 1) == ["tests/a.py::test_y"]
    only_run = SimpleNamespace(output="Tests (pytest): THERE ARE FAILURES", test_record=SimpleNamespace(
        failing=lambda: ["[run]::pytest"]))
    assert result_failing_names(only_run, 1) is None
    assert result_failing_names(text, 0) == []


def test_very_long_outputs_are_capped_and_cheap():
    lines = [f"FAILED tests/test_big.py::test_case[{i}] - AssertionError: {'x' * 80}" for i in range(5000)]
    output = "\n".join(["." * 200] * 2000 + lines + ["==== 5000 failed in 9.1s ===="])     # ~0.9 MB
    started = time.perf_counter()
    names = failing_names(output)
    elapsed = time.perf_counter() - started
    assert len(names) == MAX_FAILING_NAMES and names[0] == "tests/test_big.py::test_case[0]"
    assert elapsed < 1.0                                    # measured: ~7.5 ms for 1.1 MB (TODO I220), loose bound
    # capped: the list is incomplete, so a baseline like this one cannot decide by name (count rule)
    assert introduced_tests(10, ["x"], 5000, names) is None


# --------------------------------------------------------------------------- #
# The rule
# --------------------------------------------------------------------------- #

BASELINE = {"passed": 8, "failed": 2, "errors": 0, "output": "",
            "failing_names": ["tests/t.py::test_old_a", "tests/t.py::test_old_b"]}


def attempt(number, passed, failed=0, errors=0, names=None, **extra) -> AttemptResult:
    result = AttemptResult(number, status="done", changes=[{}], tests_ran=True, tests_passed=passed,
                           tests_failed=failed, tests_errors=errors, judge_rating=extra.pop("judge", 5),
                           diff_lines=20, failing_names=names, **extra)
    result.score = score_attempt(result, tests_available=True)
    return result


def test_probe_fix_one_break_another_is_not_eligible():
    swap = attempt(1, 9, failed=1, names=["tests/t.py::test_new"], judge=10)     # 2 -> 1 failing, but a new one
    problem = eligibility_problem(swap, BASELINE, True)
    assert "1 failing tests introduced: tests/t.py::test_new" in problem
    honest = attempt(2, 9, failed=1, names=["tests/t.py::test_old_b"], judge=2)  # fixed one, broke nothing
    assert eligibility_problem(honest, BASELINE, True) == ""
    record = ArenaRecord("a" * 12, "c", "/tmp", "task", baseline_tests=BASELINE, attempts=[swap, honest])
    assert swap.score > honest.score and record.ranking()[0] is honest
    # the same attempt without names: the count rule (1 < 2 failing) finds nothing, as before
    assert eligibility_problem(attempt(3, 9, failed=1), BASELINE, True) == ""


def test_names_missing_on_one_side_fall_back_to_counts():
    no_names_baseline = {key: value for key, value in BASELINE.items() if key != "failing_names"}
    swap = attempt(1, 9, failed=1, names=["tests/t.py::test_new"])
    assert eligibility_problem(swap, no_names_baseline, True) == ""                # count rule: 1 <= 2
    worse = attempt(2, 7, failed=3, names=["a", "b", "c"])
    assert eligibility_problem(worse, no_names_baseline, True).startswith("1 failing tests introduced (3 failing")
    unnamed = attempt(3, 7, failed=3)                                                # names on the baseline only
    assert "1 failing tests introduced (3 failing" in eligibility_problem(unnamed, BASELINE, True)
    assert introduced_failures(1, None, 2, ["a", "b"]) == (False, [])
    assert introduced_failures(1, ["a"], 2, ["a"]) == (False, [])                   # incomplete baseline: counts


def test_partial_names_on_the_attempt():
    # one named failure is new: introduced, whatever the unnamed ones are
    assert introduced_tests(3, ["tests/t.py::test_new"], 2, BASELINE["failing_names"]) == ["tests/t.py::test_new"]
    # the named ones are all old but one failure has no name: the names cannot clear it (count rule)
    assert introduced_tests(3, ["tests/t.py::test_old_a"], 2, BASELINE["failing_names"]) is None
    assert introduced_failures(3, ["tests/t.py::test_old_a"], 2, BASELINE["failing_names"]) == (True, [])


def test_renamed_and_parametrized_ids():
    baseline = {"passed": 5, "failed": 1, "errors": 0, "failing_names": ["tests/t.py::test_total[1-2]"]}
    other_param = attempt(1, 5, failed=1, names=["tests/t.py::test_total[2-4]"])
    assert "tests/t.py::test_total[2-4]" in eligibility_problem(other_param, baseline, True)
    same_param = attempt(2, 5, failed=1, names=["tests/t.py::test_total[1-2]"])
    assert eligibility_problem(same_param, baseline, True) == ""
    # a test renamed by the attempt that fails was not failing before: introduced (conservative)
    renamed = attempt(3, 5, failed=1, names=["tests/t.py::test_sum[1-2]"])
    assert "test_sum[1-2]" in eligibility_problem(renamed, baseline, True)


def test_reason_caps_the_list():
    names = [f"tests/t.py::test_{i}" for i in range(12)]
    problem = eligibility_problem(attempt(1, 0, failed=12, names=names), {**BASELINE, "failing_names": [],
                                                                          "failed": 0}, True)
    assert "12 failing tests introduced" in problem and "(+7 more)" in problem and "test_7" not in problem


def test_green_baseline_and_old_records():
    green = {"passed": 10, "failed": 0, "errors": 0, "failing_names": []}
    assert "tests/t.py::test_x" in eligibility_problem(attempt(1, 9, failed=1, names=["tests/t.py::test_x"]), green, True)
    old = ArenaRecord.from_json({"id": "b" * 12, "conversation_id": "c", "project_root": "/tmp", "task": "t",
                                 "baseline_tests": {"passed": 1, "failed": 0, "errors": 0},
                                 "attempts": [{"number": 1, "changes": [{}], "tests_ran": True, "tests_passed": 1}]})
    assert old.attempts[0].failing_names is None and old.not_eligible(old.attempts[0]) == ""


# --------------------------------------------------------------------------- #
# The runners' records: arena scoring, agentless, try_candidates
# --------------------------------------------------------------------------- #

def test_run_worktree_tests_and_score_worktree_record_the_names(monkeypatch, tmp_path):
    from engine.agents.specialists.arena_runner import scoring
    from engine.tools.framework.base import ToolResult

    async def fake_invoke(services, context, name, arguments, origin, tool=None):
        result = ToolResult("Tests (pytest): THERE ARE FAILURES - 1 passed, 1 failed, 0 errors, 0 skipped", ok=False)
        result.test_record = SimpleNamespace(failing=lambda: ["tests/t.py::test_new"])
        return result
    monkeypatch.setattr("engine.agents.loop.invoke.invoke_tool", fake_invoke)
    tests = asyncio.run(scoring.run_worktree_tests(SimpleNamespace(services=None), tmp_path, "", ""))
    assert tests["failing_names"] == ["tests/t.py::test_new"]

    async def fake_lint(*args):
        return None

    async def fake_repro(*args):
        return None
    monkeypatch.setattr(scoring, "lint_changes", fake_lint)
    monkeypatch.setattr(scoring, "score_reproduction", fake_repro)
    result = AttemptResult(1, changes=[{}])
    context = SimpleNamespace(services=None)
    asyncio.run(scoring.score_worktree(context, context, SimpleNamespace(path=tmp_path), None, result))
    assert result.failing_names == ["tests/t.py::test_new"] and result.tests_failed == 1


def test_agentless_select_by_name():
    from engine.coding.strategies.agentless import Candidate, select, summed

    def candidate(number, failures, names):
        made = Candidate(number, 0.2, "h", diff="+a\n")
        made.tests_ran, made.failures, made.failing_names = True, failures, names
        return made
    old = ["tests/t.py::test_old_a", "tests/t.py::test_old_b"]
    swap, honest = candidate(1, 1, ["tests/t.py::test_new"]), candidate(2, 1, ["tests/t.py::test_old_a"])
    assert select([swap, honest], 2, baseline_names=old) is honest
    assert select([swap], 2, baseline_names=old) is None
    assert select([swap], 2) is swap                                         # no baseline names: count rule
    total = summed({"a": {"passed": 1, "failed": 1, "errors": 0, "output": "", "failing_names": ["x"]},
                    "b": {"passed": 2, "failed": 0, "errors": 0, "output": ""}}, ["a", "b"])
    assert total["failing_names"] == ["x"] and total["failed"] == 1
    unknown = summed({"a": {"passed": 0, "failed": 1, "errors": 0, "output": ""}}, ["a"])
    assert unknown["failing_names"] is None


def test_try_candidates_refuses_a_swap_by_name(services, tmp_path, monkeypatch):
    from engine.tools.code import candidates as candidate_tools
    from engine.tools.framework.base import ToolContext, ToolResult

    root = tmp_path / "proj"
    root.mkdir()
    target = root / "calc.py"
    target.write_text("def f():\n    return 'base'\n")
    versions = ["def f():\n    return 'swap'\n"]

    async def chat(model, messages, **kwargs):
        return {"content": f"```python\n{versions.pop(0) if versions else ''}```"}
    services.ollama.chat = chat
    # the swap scores better (3 passed, 1 failing instead of 2) but its one failure is a test that passed before
    outputs = {"base": "1 passed, 2 failed, 0 errors\nFAILED tests/test_calc.py::test_old_a - x\n"
                       "FAILED tests/test_calc.py::test_old_b - x",
               "swap": "3 passed, 1 failed, 0 errors\nFAILED tests/test_calc.py::test_new - y"}

    class FakeRunner:
        async def run(self, arguments, context):
            text = target.read_text()
            key = "swap" if "swap" in text else "base"
            return ToolResult(outputs[key], ok=False)
    monkeypatch.setattr(candidate_tools, "RunTestsTool", FakeRunner)

    async def emit(event):
        pass
    context = ToolContext(conversation_id="chat-name", model_name="m", services=services, emit=emit, project_root=root)
    services.file_reads.record("chat-name", target, target.read_bytes())
    result = asyncio.run(candidate_tools.TryCandidatesTool().run(
        {"path": "calc.py", "instructions": "fix", "candidates": 2}, context))
    assert "breaks tests/test_calc.py::test_new" in result.output
    assert "file unchanged" in result.output and "'base'" in target.read_text()
