"""
The seeded-defect review benchmark (scripts/bench/review_seeded.py, review_seeded_cases.py; TODO_LIST.md CA-4), offline:
  - every case diff (clean and seeded) applies cleanly to the task's repo/ with `git apply` and gives the case's files;
  - each seeded site lies in its file; a regression or out-of-scope site lies in the changed lines of the case (a
    forgotten requirement's site is where the reverted block belongs, its file possibly no longer in the diff);
  - every kind has cases: forgotten requirement, regression (a mutant of the verification layer), out-of-scope edit;
  - the seeds are real defects: the task's hidden tests pass on the clean and out-of-scope cases and fail on the
    forgotten-requirement and regression ones;
  - the scorer on known seeds: a perfect reviewer -> recall 1 and no false positive, an empty one -> recall 0, a noisy
    one -> its false positives per 10 clean diffs; the line tolerance is a closed window;
  - the reviewer entry point (IndependentReviewer + the deterministic re-check) carries the scripted findings through:
    the oracle keeps recall 1 with no false positive, and the reviewer's task holds the case's diff.
"""

from __future__ import annotations

import asyncio
import importlib
import shutil
import subprocess
from pathlib import Path

import pytest

from tests.support.script_folders import add_script_folders

add_script_folders("bench")
cases_module = importlib.import_module("review_seeded_cases")
bench = importlib.import_module("review_seeded")

GIT = shutil.which("git")


@pytest.fixture(scope="module")
def cases():
    return cases_module.build_cases()


def test_every_kind_has_cases(cases):
    kinds = {kind: sum(case.kind == kind for case in cases) for kind in cases_module.KINDS}
    assert kinds[cases_module.CLEAN] == 32                       # one clean diff per v2 task
    assert kinds[cases_module.MISSING] >= 20
    assert kinds[cases_module.REGRESSION] >= 20
    assert kinds[cases_module.OUT_OF_SCOPE] >= 20
    assert all(len(case.seeds) == (case.kind != cases_module.CLEAN) for case in cases)


def test_regression_seeds_come_from_the_mutation_sites(cases):
    regressions = [case for case in cases if case.kind == cases_module.REGRESSION]
    operators = {seed.note.split(":")[0] for case in regressions for seed in case.seeds}
    assert operators <= {"comparison", "boolean", "arithmetic", "constant", "return", "condition", "statement"}
    assert len({case.task for case in regressions}) == len(regressions)


@pytest.mark.skipif(GIT is None, reason="git is not installed")
def test_every_case_diff_applies_cleanly(cases, tmp_path):
    for index, case in enumerate(cases):
        work = tmp_path / str(index)
        shutil.copytree(case.repo, work, ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".pytest_cache"))
        done = subprocess.run([GIT, "apply", "--whitespace=nowarn", "-"], cwd=work, input=case.diff, text=True,
                              capture_output=True, timeout=60)
        assert done.returncode == 0, f"{case.name}: {done.stderr}"
        for relative, text in case.after.items():
            path = work / relative
            if text is None:
                assert not path.exists(), case.name
            else:
                assert path.read_text(encoding="utf-8") == text, f"{case.name}: {relative}"


def test_seeds_point_at_changed_lines_of_the_case(cases):
    for case in cases:
        for seed in case.seeds:
            text = case.after[seed.file]
            assert 1 <= seed.start <= seed.end <= max(1, len(text.splitlines())), case.name
            if seed.kind == cases_module.MISSING:
                continue                      # where the reverted block belongs (its file may be out of the diff)
            assert f"b/{seed.file}" in case.diff, case.name
            original = case.repo / seed.file
            before = original.read_text(encoding="utf-8") if original.is_file() else ""
            changed = cases_module.changed_range(before, text)
            assert changed is not None and changed[0] <= seed.end and seed.start <= changed[1], case.name


def test_python_seeds_still_parse(cases):
    for case in cases:
        for relative, text in case.after.items():
            if text is not None and relative.endswith(".py"):
                assert cases_module.parses(relative, text), f"{case.name}: {relative}"


def test_the_seeds_are_real_defects_for_the_hidden_tests(cases):
    import sys

    by_kind = {case.kind: case for case in cases if case.task == "01_invoice_rounding"}
    assert set(by_kind) == set(cases_module.KINDS)
    assert cases_module.hidden_tests_fail(by_kind[cases_module.CLEAN], sys.executable) is False
    assert cases_module.hidden_tests_fail(by_kind[cases_module.OUT_OF_SCOPE], sys.executable) is False
    assert cases_module.hidden_tests_fail(by_kind[cases_module.REGRESSION], sys.executable) is True
    assert cases_module.hidden_tests_fail(by_kind[cases_module.MISSING], sys.executable) is True
    node_task = next(case for case in cases if case.task == "19_js_double_discount")
    assert cases_module.hidden_tests_fail(node_task, sys.executable) is None


def test_a_file_diff_marks_a_missing_final_newline_and_new_files():
    diff = cases_module.file_diff("a.txt", "one\ntwo", "one\nthree")
    assert "-two\n\\ No newline at end of file\n+three\n\\ No newline at end of file\n" in diff
    created = cases_module.file_diff("new.py", None, "x = 1\n")
    assert created.startswith("diff --git a/new.py b/new.py\nnew file mode 100644\n--- /dev/null\n+++ b/new.py\n")
    assert cases_module.file_diff("same.py", "x\n", "x\n") == ""


# --------------------------------------------------------------------------- #
# Scorer
# --------------------------------------------------------------------------- #

def rows_for(cases, reviewer, shown=True):
    rows = []
    for case in cases:
        findings = [{"file": raw["evidence"].rsplit(":", 1)[0], "line": int(raw["evidence"].rsplit(":", 1)[1]),
                     "shown": shown} for raw in reviewer(case)]
        rows.append({"kind": case.kind, "seeds": [s.to_dict() for s in case.seeds], "findings": findings,
                     "seconds": 0.01})
    return rows


def test_a_perfect_reviewer_scores_recall_one_and_no_false_positive(cases):
    summary = bench.score(rows_for(cases, bench.oracle_reviewer))
    assert summary["recall"] == 1.0
    assert all(kind["recall"] == 1.0 for kind in summary["by_kind"].values())
    assert summary["false_positives"] == 0 and summary["fp_per_10_clean"] == 0.0
    assert summary["extra_per_seeded"] == 0.0
    assert summary["targets"]["met"]


def test_an_empty_reviewer_scores_recall_zero(cases):
    summary = bench.score(rows_for(cases, bench.empty_reviewer))
    assert summary["recall"] == 0.0 and summary["found"] == 0
    assert summary["fp_per_10_clean"] == 0.0
    assert not summary["targets"]["met"]


def test_findings_on_clean_diffs_are_false_positives(cases):
    def noisy(case):
        return [{"evidence": f"{path}:1"} for path in sorted(case.after)[:1]]

    summary = bench.score(rows_for(cases, noisy))
    assert summary["false_positives"] == summary["clean_diffs"]
    assert summary["fp_per_10_clean"] == 10.0
    refuted = bench.score(rows_for(cases, noisy, shown=False))          # refuted by the re-check: not shown
    assert refuted["false_positives"] == 0 and refuted["recall"] == 0.0


def test_the_line_tolerance_is_a_closed_window():
    seed = {"kind": cases_module.REGRESSION, "file": "pkg/a.py", "start": 10, "end": 12}
    assert bench.matches({"file": "pkg/a.py", "line": 7}, seed, 3)
    assert bench.matches({"file": "./pkg/a.py", "line": 15}, seed, 3)
    assert not bench.matches({"file": "pkg/a.py", "line": 16}, seed, 3)
    assert not bench.matches({"file": "pkg/b.py", "line": 11}, seed, 3)
    assert not bench.matches({"file": "pkg/a.py", "line": None}, seed, 3)


# --------------------------------------------------------------------------- #
# Through the reviewer entry point
# --------------------------------------------------------------------------- #

def test_the_oracle_through_the_reviewer_keeps_recall_one(cases):
    chosen = [case for case in cases if case.task in ("01_invoice_rounding", "19_js_double_discount",
                                                      "27_rust_roman")]
    rows = asyncio.run(bench.run_cases(chosen, bench.oracle_reviewer, "oracle"))
    assert all(row["reviewed"] and not row["error"] for row in rows)
    summary = bench.score(rows)
    assert summary["seeds"] >= 7 and summary["recall"] == 1.0 and summary["recall_before_recheck"] == 1.0
    assert summary["false_positives"] == 0


def test_the_reviewer_task_holds_the_case_diff(cases, tmp_path):
    case = next(c for c in cases if c.name == "01_invoice_rounding/regression")
    seen = []

    class Recording(bench.ScriptedSession):
        async def start(self, task):
            seen.append(task)
            return await super().start(task)

    original = bench.ScriptedSession
    bench.ScriptedSession = Recording
    try:
        row = asyncio.run(bench.review_case(case, bench.empty_reviewer, "empty", tmp_path))
    finally:
        bench.ScriptedSession = original
    assert row["findings"] == [] and row["seconds"] >= 0
    assert case.diff.strip() in seen[0] and case.prompt[:40] in seen[0]
    assert not (tmp_path / "01_invoice_rounding__regression").exists()     # the project copy is removed


def test_the_scope_baseline_finds_only_out_of_scope_edits(cases):
    rows = asyncio.run(bench.run_cases(cases, bench.scope_reviewer, "scope"))
    summary = bench.score(rows)
    assert summary["by_kind"][cases_module.OUT_OF_SCOPE]["recall"] == 1.0
    assert summary["by_kind"][cases_module.MISSING]["found"] == 0
    assert summary["fp_per_10_clean"] == 0.0


def test_the_command_line_writes_its_json(tmp_path, capsys):
    out = tmp_path / "seeded.json"
    assert bench.main(["--reviewer", "oracle", "--tasks", "01_invoice_rounding", "--json", str(out)]) == 0
    assert "targets (recall >= 0.7" in capsys.readouterr().out
    assert Path(out).read_text(encoding="utf-8").count('"case"') == 4


# --------------------------------------------------------------------------- #
# A real model as the reviewer (review_seeded_model.py, PC-8.8), with Ollama faked
# --------------------------------------------------------------------------- #

def test_a_model_reviewer_goes_through_ollama_chat_and_the_same_scoring(cases):
    import httpx

    model_module = importlib.import_module("review_seeded_model")
    case = next(c for c in cases if c.name == "01_invoice_rounding/regression")
    seed = case.seeds[0]
    asked = []

    def handler(request: httpx.Request) -> httpx.Response:
        import json as _json
        body = _json.loads(request.content)
        asked.append(body)
        answer = {"summary": "one regression", "findings": [
            {"severity": "high", "category": "regression", "evidence": f"{seed.file}:{seed.start}",
             "message": "this line changed the rounding"}]}
        return httpx.Response(200, json={"message": {"content": _json.dumps(answer)}, "eval_count": 30,
                                         "prompt_eval_count": 900})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))

    def maker():
        return model_module.OllamaSession("qwen3.5:9b", client=client)

    rows = asyncio.run(bench.run_cases([case], None, "model", maker))
    assert asked and asked[0]["model"] == "qwen3.5:9b" and asked[0]["stream"] is False
    assert case.diff.strip() in asked[0]["messages"][0]["content"]
    assert rows[0]["reviewed"] and rows[0]["tokens"] >= 930
    assert bench.score(rows)["found"] == 1

