"""
SKC-2, grading and the benchmark (engine/memory/skill_evals/graders.py, benchmark.py), with a fake grader model:

  - the deterministic checks: file_exists (glob), contains / regex (a named file, or the answer plus the files the run
    wrote, never the input files it was given), json_field (exists, equals, numbers as numbers), a script without a
    sandbox is never run and fails with the reason; a path out of the folder is refused;
  - the free-text statements go to the model in one call, fenced as data; its evidence is kept; a statement it does
    not answer fails; the pass rate is weighted;
  - the benchmark: sample standard deviation, the with - without delta as signed strings, null when a metric is
    missing, the notes (a statement that does not tell the configurations apart, a flaky case), benchmark.md.
"""

from __future__ import annotations

import asyncio
import json
import math

import pytest

from engine.memory.skill_evals import benchmark, graders, workspace


def run(coroutine):
    return asyncio.run(coroutine)


@pytest.fixture
def outputs(tmp_path):
    folder = tmp_path / "outputs"
    (folder / "sub").mkdir(parents=True)
    (folder / "summary.md").write_text("Total revenue: 693.5\nRow 4 is negative.\n", encoding="utf-8")
    (folder / "sub" / "result.json").write_text(json.dumps({"totals": {"revenue": 693.5}, "rows": [1, 2]}))
    (folder / "orders.csv").write_text("secret-input-word\n", encoding="utf-8")
    (folder / "chart.png").write_bytes(b"\x89PNG\r\n")
    return folder


def check(spec, outputs, response="", inputs=frozenset({"orders.csv"})):
    return graders.check({**spec, "statement": "s"}, outputs, response, None, set(inputs))


def test_deterministic_checks(outputs):
    assert check({"type": "file_exists", "path": "*.md"}, outputs) == (True, "found: summary.md")
    assert check({"type": "file_exists", "path": "report.pdf"}, outputs)[0] is False
    for path in ("**/summary.md", "**/result.json", "sub/**/result.json"):      # "**/": this folder or any below it
        assert check({"type": "file_exists", "path": path}, outputs)[0], path
    assert not check({"type": "file_exists", "path": "**/mary.md"}, outputs)[0]
    assert check({"type": "contains", "text": "693.5"}, outputs)[0]
    assert check({"type": "contains", "text": "row 4", "ignore_case": True, "file": "summary.md"}, outputs)[0]
    assert not check({"type": "contains", "text": "row 4", "file": "summary.md"}, outputs)[0]
    assert not check({"type": "contains", "text": "secret-input-word"}, outputs)[0]        # an input, not its work
    assert check({"type": "contains", "text": "done"}, outputs, response="All done.")[0]
    assert check({"type": "regex", "pattern": r"^Total revenue: \d+", "file": "summary.md"}, outputs) == \
        (True, "matched 'Total revenue: 693'")
    assert check({"type": "contains", "text": "x", "file": "../../etc/passwd"}, outputs)[0] is False
    assert check({"type": "json_field", "file": "sub/result.json", "field": "totals.revenue", "equals": "693.50"},
                 outputs) == (True, "totals.revenue = 693.5")
    assert check({"type": "json_field", "file": "sub/result.json", "field": "rows.1", "equals": 2}, outputs)[0]
    assert check({"type": "json_field", "file": "sub/result.json", "field": "totals.cost"}, outputs) == \
        (False, "no field totals.cost")
    assert check({"type": "json_field", "file": "summary.md", "field": "a"}, outputs)[1] == "summary.md is not valid JSON"
    files = {item["name"]: (item["kind"], item["input"]) for item in graders.output_files(outputs, {"orders.csv"})}
    assert files == {"chart.png": ("image", False), "orders.csv": ("text", True), "sub/result.json": ("text", False),
                     "summary.md": ("text", False)}


def test_a_script_runs_only_in_the_sandbox(outputs, tmp_path, monkeypatch):
    case_folder = tmp_path / "case"
    (case_folder / "graders").mkdir(parents=True)
    (case_folder / "graders" / "check.py").write_text("import sys; sys.exit(0)\n")
    monkeypatch.setattr(graders.shutil, "which", lambda name: None)
    passed, evidence = graders.check({"type": "script", "script": "check.py", "statement": "s"}, outputs, "", case_folder)
    assert not passed and "no sandbox" in evidence
    assert graders.check({"type": "script", "script": "missing.py", "statement": "s"}, outputs, "", case_folder)[0] is False
    monkeypatch.setattr(graders.shutil, "which", lambda name: "/usr/bin/bwrap")
    built = graders.sandbox_command(case_folder / "graders" / "check.py", outputs)
    assert built[:2] == ["/usr/bin/bwrap", "--ro-bind"] and "--unshare-all" in built and "/tmp/work" in built
    assert built[-1] == "/tmp/check.py" and built[built.index("--chdir") + 1] == "/tmp/work"


def test_the_model_grades_free_text_statements_in_one_call_with_evidence(outputs):
    asked = []

    async def ask(model, messages, schema):
        asked.append((model, messages))
        return {"results": [{"index": 1, "passed": True, "evidence": "'Total revenue: 693.5'"}], "notes": "fine"}

    case = {"name": "c", "prompt": "Sum it", "expected_outcome": "693.5", "folder": "", "graders": [
        {"type": "llm", "statement": "states the total", "weight": 1},
        {"type": "contains", "text": "Row 4", "statement": "names row 4", "weight": 1},
        {"type": "tool_used", "statement": "read the csv", "weight": 2, "warning": "graded by the model"}]}
    graded = run(graders.grade(case, outputs, "Done: see summary.md", ask, "judge", {"orders.csv"}))
    assert len(asked) == 1 and asked[0][0] == "judge"
    content = asked[0][1][1]["content"]
    assert "<<<FILE summary.md" in content and "secret-input-word" not in content and "1. states the total" in content
    assert [(e["passed"], e["grader"]) for e in graded["expectations"]] == [(True, "model"), (True, "check"),
                                                                             (False, "model")]
    assert graded["expectations"][2]["evidence"] == "no verdict from the grader model"
    assert graded["summary"] == {"passed": 2, "failed": 1, "total": 3, "pass_rate": 0.5}
    assert graded["eval_feedback"] == {"overall": "fine"} and graded["grader_model"] == "judge"


def test_a_model_that_does_not_answer_json_fails_its_statements(outputs):
    async def ask(model, messages, schema):
        from engine.memory.skill_evals.model_ask import parse
        return parse("I think it passed")

    case = {"name": "c", "prompt": "p", "folder": "", "graders": [{"type": "llm", "statement": "x", "weight": 1}]}
    graded = run(graders.grade(case, outputs, "", ask, "m"))
    assert graded["summary"]["pass_rate"] == 0.0 and graded["expectations"][0]["evidence"].startswith("no verdict")


def _graded_run(folder, case, config, number, rate, seconds, tokens, texts=("a",), passed=None, reps=2):
    run_dir = workspace.run_dir(folder, case, config, number, reps)
    flags = passed if passed is not None else [rate >= 0.5] * len(texts)
    workspace.write_json(run_dir / "grading.json", {
        "expectations": [{"text": t, "passed": p, "evidence": ""} for t, p in zip(texts, flags)],
        "summary": {"passed": sum(flags), "failed": len(flags) - sum(flags), "total": len(flags), "pass_rate": rate}})
    workspace.write_json(run_dir / "timing.json", {"total_duration_seconds": seconds, "total_tokens": tokens,
                                                   "status": "finished"})


def test_the_benchmark_has_mean_spread_delta_and_notes(tmp_path):
    folder = tmp_path / "iteration-1"
    for number, (rate, seconds, tokens) in enumerate([(1.0, 40.0, 3000), (0.5, 50.0, 5000)], 1):
        _graded_run(folder, "c1", "with_skill", number, rate, seconds, tokens, texts=("same", "x"), passed=[True, rate == 1.0])
    for number, (rate, seconds) in enumerate([(0.0, 30.0), (0.5, 20.0)], 1):
        _graded_run(folder, "c1", "without_skill", number, rate, seconds, 0, texts=("same", "x"), passed=[True, False])
    data = benchmark.build(folder, {"cases": ["c1"], "configs": ["with_skill", "without_skill"], "repetitions": 2,
                                    "skill_name": "csv", "model": "m", "iteration": 1})
    summary = data["run_summary"]
    assert summary["with_skill"]["pass_rate"] == {"mean": 0.75, "stddev": round(math.sqrt(0.125), 4), "min": 0.5,
                                                  "max": 1.0}
    assert summary["with_skill"]["tokens"]["mean"] == 4000 and summary["without_skill"]["tokens"] is None
    assert summary["delta"] == {"pass_rate": "+0.50", "time_seconds": "+20.0", "tokens": None,
                                "of": "with_skill - without_skill"}
    runs = data["runs"]
    assert [(r["configuration"], r["run_number"]) for r in runs] == [("with_skill", 1), ("with_skill", 2),
                                                                      ("without_skill", 1), ("without_skill", 2)]
    assert runs[0]["result"]["time_seconds"] == 40.0 and runs[2]["result"]["tokens"] is None
    notes = " | ".join(data["notes"])
    assert "without_skill: 2 of 2 runs recorded no token count" in notes
    assert "'c1: same' passes in every run of every configuration" in notes
    assert "c1 (with_skill) varies widely" in notes
    md = (folder / "benchmark.md").read_text(encoding="utf-8")
    assert "| with_skill | 75% ± 35% | 45.0 ± 7.1 | 4000 ± 1414 | 2 |" in md and "Delta (with_skill - without_skill)" in md
    assert json.loads((folder / "benchmark.json").read_text())["metadata"]["runs_per_configuration"] == 2


def test_stats_of_one_value_and_none():
    assert benchmark.stats([0.5]) == {"mean": 0.5, "stddev": 0.0, "min": 0.5, "max": 0.5}
    assert benchmark.stats([]) is None


@pytest.mark.skipif(graders.shutil.which("bwrap") is None, reason="bubblewrap not available")
def test_a_script_reads_the_outputs_but_cannot_write_them_or_reach_the_network(outputs, tmp_path):
    case_folder = tmp_path / "case"
    case_folder.mkdir()
    (case_folder / "ok.py").write_text("import pathlib, sys\nsys.exit(0 if '693.5' in pathlib.Path('summary.md')"
                                       ".read_text() else 1)\n")
    (case_folder / "write.py").write_text("open('x.txt', 'w').write('1')\n")
    (case_folder / "net.py").write_text("import socket\nsocket.create_connection(('1.1.1.1', 80), timeout=2)\n")
    grade = lambda name: graders.check({"type": "script", "script": name, "statement": "s"}, outputs, "", case_folder)  # noqa: E731
    assert grade("ok.py") == (True, "exit code 0")
    assert grade("write.py")[0] is False and not (outputs / "x.txt").exists()
    assert grade("net.py")[0] is False
