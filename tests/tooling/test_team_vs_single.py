"""
PC-7.5, scripts/bench/team_vs_single.py: the plan (arms rotating, the same budget per task, resume probes), its
duration estimate and --dry-run, the summary and the rule that enables automatic orchestration per kind of work,
the run loop with a fake runner (no engine, no GPU, no model), the bench scenarios of the arms, and
scripts/bench/phase_compare.py on recorded phases.
"""

from __future__ import annotations

import importlib
import json
from pathlib import Path

from tests.support.script_folders import add_script_folders

add_script_folders("bench")
tvs = importlib.import_module("team_vs_single")
scenarios = importlib.import_module("coding_bench_scenarios")
phase_compare = importlib.import_module("phase_compare")

BUDGETS = {task: 600.0 for task, _ in tvs.TASKS + tvs.EXTENDED}


def test_the_plan_rotates_the_arms_at_the_same_budget_and_adds_resume_probes():
    runs = tvs.plan(budget_of=BUDGETS)
    main = [run for run in runs if not run.resume]
    assert len(main) == 3 * len(tvs.TASKS) and {run.budget_s for run in runs} == {600.0}
    assert [run.arm for run in main[:3]] == ["single", "delegated", "team"]
    assert [run.arm for run in main[3:6]] == ["delegated", "team", "single"]        # no arm always first
    for task, _ in tvs.TASKS:
        assert sorted(run.arm for run in main if run.task == task) == sorted(tvs.ARMS)
    probes = [run for run in runs if run.resume]
    assert len(probes) == 3 * len(tvs.RESUME_TASKS) and {run.task for run in probes} == set(tvs.RESUME_TASKS)
    assert len(tvs.plan(repeat=2, resume=False, budget_of=BUDGETS)) == 2 * len(main)
    assert len(tvs.plan(resume=False, budget_of=BUDGETS, extended=True)) == 3 * len(tvs.TASKS + tvs.EXTENDED)
    only = tvs.plan(tasks=["06_shapes_refactor"], resume=False, budget_of=BUDGETS)
    assert {run.task for run in only} == {"06_shapes_refactor"}


def test_the_estimate_and_the_dry_run(capsys):
    runs = tvs.plan(budget_of=BUDGETS, resume=False)
    times = tvs.estimate(runs)
    assert times["max_s"] == len(runs) * (600 + tvs.SETUP_S) and times["expected_s"] < times["max_s"]
    assert tvs.main(["--dry-run"]) == 0                                             # the real task budgets
    out = capsys.readouterr().out
    assert out.startswith("PC-7.5 team vs single: 15 runs") and "expected about" in out and "resume" in out
    default = tvs.estimate(tvs.plan())
    assert default["expected_s"] < 5 * 3600                                         # the owner's trial rule


def row(arm, category, passed, seconds=100.0, false_done=False, tokens=1000, resume=False):
    return {"arm": arm, "category": category, "passed": passed, "seconds": seconds, "false_done": false_done,
            "prompt_tokens": tokens, "output_tokens": 0, "resume": resume}


def test_summary_and_the_rule_per_kind_of_work():
    rows = [row("single", "monorepo", False), row("single", "monorepo", True, 300),
            row("team", "monorepo", True, 350), row("team", "monorepo", True, 400),
            row("delegated", "monorepo", False), row("delegated", "monorepo", False),
            row("single", "bugfix_single", True, 60), row("team", "bugfix_single", True, 200),
            row("delegated", "bugfix_single", True, 70),
            row("team", "monorepo", True, resume=True), row("single", "monorepo", False, resume=True)]
    table = tvs.summarize(rows)
    assert table["monorepo"]["team"] == {"runs": 2, "correct": 2, "false_done": 0, "resumes": 1, "resumes_ok": 1,
                                         "first_valid_s": 375.0, "tokens": 1000.0}
    assert table["all"]["single"]["runs"] == 3 and table["monorepo"]["single"]["resumes_ok"] == 0
    decision = tvs.decide(table)
    assert decision["monorepo"] == "team" and decision["bugfix_single"] == "single"
    claims = tvs.summarize([row("single", "x", True), row("team", "x", True, false_done=True),
                            row("team", "x", True)])
    claims["x"]["single"]["correct"] = 0                                            # the team solves more...
    assert tvs.decide(claims)["x"] == "single"                                      # ...but claims a false "done"
    slow = tvs.summarize([row("single", "y", False), row("single", "y", True, 100), row("team", "y", True, 400),
                          row("team", "y", True, 400)])
    assert tvs.decide(slow)["y"] == "single"                                        # 4x later: not worth it
    text = tvs.render_summary(table, decision)
    assert "| monorepo | team | 2 | 2 | 0 | 375.0 | 1000.0 | 1/1 |" in text and "- monorepo: team" in text


def test_execute_appends_every_row_as_it_ends(tmp_path: Path):
    runs = tvs.plan(budget_of=BUDGETS, tasks=["01_invoice_rounding"])
    seen = []

    def fake(run):
        seen.append(run)
        return {"passed": run.arm == "team", "seconds": 12.0, "claimed_done": True, "false_done": run.arm != "team",
                "prompt_tokens": 10, "output_tokens": 5, "ignored": "x"}

    output = tmp_path / "trial.jsonl"
    rows = tvs.execute(runs, fake, output)
    assert seen == runs and len(rows) == len(runs) == len(output.read_text().splitlines())
    first = json.loads(output.read_text().splitlines()[0])
    assert set(first) == {"arm", "task", "category", "repeat", "resume", "budget_s", "passed", "claimed_done",
                          "false_done", "seconds", "prompt_tokens", "output_tokens"}
    assert tvs.main(["--report", str(output)]) == 0


def test_the_arms_scenarios_add_one_note_to_the_same_prompt():
    assert set(tvs.SCENARIO.values()) <= set(scenarios.SCENARIOS)
    assert scenarios.prompt_for("single", "Fix it.").endswith("do not delegate it to sub-agents or a team.")
    assert "team_task" in scenarios.prompt_for("team", "Fix it.")
    assert scenarios.prompt_for("delegation", "Fix it.") == "Fix it." + scenarios.DELEGATION_NOTE
    assert scenarios.prompt_for(None, "Fix it.") == scenarios.prompt_for("concurrent", "Fix it.") == "Fix it."
    assert scenarios.delegations({"team_task": 1, "delegate_task": 2, "read_file": 5}) == 3


def test_phase_compare_reads_bench_rows_traces_and_folders(tmp_path: Path, capsys):
    rows = tmp_path / "results.jsonl"
    rows.write_text("".join(json.dumps({"label": label, "phases": {"generation": value}}) + "\n"
                            for label, value in (("a", 10), ("a", 11), ("a", 12), ("b", 5), ("b", 6), ("b", 5.5))))
    traces = tmp_path / "traces"
    traces.mkdir()
    for index in range(3):
        (traces / f"t{index}.jsonl").write_text(json.dumps({"type": "call"}) + "\n" + json.dumps(
            {"type": "phases", "time": 1, "prefill_s": 1.0, "decode_s": 9.0 + index}) + "\n")
    assert phase_compare.main([str(rows), str(rows), "--baseline-label", "a", "--candidate-label", "b"]) == 0
    out = capsys.readouterr().out
    assert "runs: baseline 3, candidate 3" in out and "candidate faster" in out
    assert phase_compare.main([str(traces), str(rows), "--candidate-label", "b", "--json"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["phases"]["inference"]["baseline_s"] == 11.0 and result["runs"] == [3, 3]
