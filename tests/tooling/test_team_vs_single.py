"""
PC-7.5, scripts/bench/team_vs_single.py: the plan (arms rotating, the same budget per task, resume probes), its
duration estimate and --dry-run, the summary and the rule that enables automatic orchestration per kind of work,
the run loop with a fake runner (no engine, no GPU, no model), the bench scenarios of the arms, and
scripts/bench/phase_compare.py on recorded phases. The time to the first valid patch (team_checkpoints.py: candidates
registered during a run, verified in order after it) and the team arm through the project coordinator
(team_project_arm.py: its plan, its candidates from the Arena record, the resume probe across a restart), with fakes.
"""

from __future__ import annotations

import importlib
import json
from pathlib import Path
from types import SimpleNamespace

from tests.support.script_folders import add_script_folders

add_script_folders("bench")
tvs = importlib.import_module("team_vs_single")
scenarios = importlib.import_module("coding_bench_scenarios")
phase_compare = importlib.import_module("phase_compare")
checkpoints = importlib.import_module("team_checkpoints")
project_arm = importlib.import_module("team_project_arm")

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


# --------------------------------------------------------------------------- #
# The first valid patch and the team arm through the project coordinator
# --------------------------------------------------------------------------- #

class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


def test_the_first_valid_patch_is_the_first_checkpoint_that_passes():
    found = checkpoints.Checkpoints(limit=3)
    assert found.add(30, {"a.py": b"1"}, "folder") and not found.add(40, {"a.py": b"1"})    # the same files twice
    assert not found.add(45, {})
    assert found.add(60, {"a.py": b"2"}) and found.add(90, {"a.py": b"3"}) and not found.add(99, {"a.py": b"4"})
    graded = []

    def grade(candidate):
        graded.append(candidate.seconds)
        return candidate.files["a.py"] == b"2"

    result = checkpoints.first_valid(found, grade, 120.0, True)
    assert graded == [30.0, 60.0] and result == {"first_valid_s": 60.0, "first_valid_from": "",
                                                 "checkpoints": 4, "checkpoints_tried": 2}
    assert checkpoints.first_valid(found, lambda c: False, 120.0, True)["first_valid_s"] == 120.0   # the upper bound
    assert checkpoints.first_valid(found, lambda c: False, 120.0, False)["first_valid_s"] is None
    assert checkpoints.first_valid(found, lambda c: True, 20.0, True)["first_valid_s"] == 20.0  # never past the end


def test_the_watcher_arms_on_the_fresh_copy_then_registers_each_change(tmp_path: Path):
    from coding_bench_tasks import snapshot_files

    work = tmp_path / "work"
    clock = Clock()
    found = checkpoints.Checkpoints()
    watcher = checkpoints.Watcher(work, {"a.py": "x", "b.py": "y"}, found, clock=clock)
    watcher.look()                                                  # no copy yet
    work.mkdir()
    (work / "a.py").write_text("one\n")
    watcher.look()                                                  # a copy in progress: not armed
    assert not watcher.armed and found.items == []
    (work / "b.py").write_text("two\n")
    pristine = snapshot_files(work)
    watcher = checkpoints.Watcher(work, pristine, found, clock=clock)
    watcher.look()
    assert watcher.armed and found.items == []
    clock.now = 42.0
    (work / "a.py").write_text("changed\n")
    (work / "b.py").unlink()
    (work / "__pycache__").mkdir()
    (work / "__pycache__" / "a.pyc").write_bytes(b"cache")
    watcher.look()
    watcher.look()                                                  # nothing new: no second candidate
    assert [(c.seconds, c.files, c.source) for c in found.items] == [(42.0, {"a.py": b"changed\n", "b.py": None},
                                                                      "folder")]
    with checkpoints.Watcher(work, pristine, found, every_s=0.01):  # the thread starts and stops cleanly
        pass


def test_the_team_candidates_come_from_the_projects_arena_record(tmp_path: Path):
    arenas = tmp_path / "arenas"
    arenas.mkdir()
    record = {"attempts": [{"number": 3, "changes": [{"path": "a.py", "before": "x", "after": "tested"}]},
                           {"number": 2, "changes": [{"path": "a.py", "before": "x", "after": "fixed"},
                                                     {"path": "old.py", "before": "o", "after": None}]},
                           {"number": 1000, "changes": [{"path": "a.py", "after": "integrated"}]}]}
    (arenas / "ar1.json").write_text(json.dumps(record))
    assert checkpoints.arena_files(tmp_path, "ar1", [2]) == {"a.py": b"fixed", "old.py": None}
    assert checkpoints.arena_files(tmp_path, "ar1", [2, 3]) == {"a.py": b"tested", "old.py": None}
    assert checkpoints.arena_files(None, "ar1", [2]) == {} and checkpoints.arena_files(tmp_path, "../x", [2]) == {}


class Engine:
    """The projects API of a staging engine, scripted: each GET returns the next view (the last one repeats)."""

    def __init__(self, views):
        self.views, self.calls = list(views), []

    def get(self, path):
        self.calls.append(("GET", path))
        return self.views.pop(0) if len(self.views) > 1 else self.views[0]

    def post(self, path, body=None):
        self.calls.append(("POST", path, body))
        return {"id": "p1234567890"} if path == project_arm.ROUTE else {}


def task_view(task_id, seq, status, diff_lines=0):
    return {"id": task_id, "seq": seq, "status": status, "result": {"diff_lines": diff_lines}}


def project_view(status, tasks, **extra):
    return {"status": status, "running": status == "running", "tasks": tasks,
            "budget": {"tokens": {"used": 5000}}, **extra}


def test_the_team_arm_is_a_project_whose_patch_is_applied_then_graded(tmp_path: Path):
    running = [task_view("explore", 1, "done"), task_view("fix", 2, "running")]
    fixed = [task_view("explore", 1, "done"), task_view("fix", 2, "done", 4), task_view("test", 3, "running")]
    done = [task_view("explore", 1, "done"), task_view("fix", 2, "done", 4), task_view("test", 3, "done", 6)]
    engine = Engine([project_view("running", running), project_view("running", fixed),
                     project_view("done", done, integration={"status": "ready", "arena_id": "ar1"},
                                  outcome={"level": "plausible_fix"})])
    (tmp_path / "arenas").mkdir()
    (tmp_path / "arenas" / "ar1.json").write_text(json.dumps({"attempts": [
        {"number": 2, "changes": [{"path": "a.py", "after": "fixed"}]},
        {"number": 3, "changes": [{"path": "test_a.py", "after": "test"}]}]}))
    clock, graded = Clock(), []
    arm = project_arm.ProjectArm(engine, "qwen3.5:9b", tmp_path, prepare=lambda *a: {"a.py": "x"},
                                 grade=lambda *a: {"passed": True},
                                 grade_candidate=lambda task, folder, files, options: graded.append(files) or True,
                                 sleep=clock.sleep, clock=clock)
    task = SimpleNamespace(id="01_x", spec={"prompt": " Fix it. "})
    row = arm(task, tmp_path / "work", tmp_path / "runs", None, 300.0)
    created = engine.calls[0]
    assert created[2]["plan"] == project_arm.TEAM_PLAN and created[2]["budget"] == {"seconds": 300}
    assert created[2]["goal"] == "Fix it." and created[2]["run"] is True
    assert ("POST", f"{project_arm.ROUTE}/p1234567890/apply", {"confirm": True, "unverified": True}) in engine.calls
    assert graded == [{"a.py": b"fixed"}]                           # the first candidate passed: none graded after
    assert row["passed"] and row["claimed_done"] and not row["false_done"] and row["prompt_tokens"] == 5000
    assert row["first_valid_s"] == 5.0 and row["seconds"] == 10.0 and row["first_valid_from"] == "tasks fix"
    assert row["outcome"] == "plausible_fix" and row["resumed"] is False
    assert [p["id"] for p in project_arm.TEAM_PLAN] == ["explore", "fix", "test"]


def test_the_team_resume_probe_restarts_the_engine_then_runs_the_project_again(tmp_path: Path):
    running = project_view("running", [task_view("fix", 2, "running")])
    engine = Engine([running] * 30 + [project_view("blocked", [task_view("fix", 2, "stopped")])])
    clock, restarts = Clock(), []
    arm = project_arm.ProjectArm(engine, "m", None, restart=lambda: restarts.append(clock.now),
                                 prepare=lambda *a: {}, grade=lambda *a: {"passed": False},
                                 sleep=clock.sleep, clock=clock, resume_at=0.4)
    row = arm(SimpleNamespace(id="t", spec={"prompt": "p"}), tmp_path / "w", tmp_path / "r", None, 100.0, resume=True)
    assert restarts == [40.0] and row["resumed"] and not row["passed"] and row["first_valid_s"] is None
    posts = [call[1].rsplit("/", 1)[-1] for call in engine.calls if call[0] == "POST"]
    assert posts == ["agents", "run"]                               # created, then resumed once; never applied
    stuck, later = Engine([running]), Clock()
    arm = project_arm.ProjectArm(stuck, "m", prepare=lambda *a: {}, grade=lambda *a: {"passed": False},
                                 sleep=later.sleep, clock=later)
    arm(SimpleNamespace(id="t", spec={"prompt": "p"}), tmp_path / "w2", tmp_path / "r2", None, 100.0)
    assert stuck.calls[-2][1].endswith("/stop")                     # past its budget and margin: stopped


def test_rows_keep_the_first_valid_patch_and_the_end_of_run_bound(tmp_path: Path):
    runs = tvs.plan(budget_of=BUDGETS, tasks=["01_invoice_rounding"], resume=False)
    results = {"single": {"passed": True, "seconds": 100.0, "first_valid_s": 40.0, "first_valid_from": "folder"},
               "delegated": {"passed": False, "seconds": 90.0, "first_valid_s": None},
               "team": {"passed": True, "seconds": 200.0}}
    rows = tvs.execute(runs, lambda run: results[run.arm], tmp_path / "rows.jsonl")
    single = next(row for row in rows if row["arm"] == "single")
    assert single["first_valid_s"] == 40.0 and single["seconds"] == 100.0
    assert "first_valid_s" not in next(row for row in rows if row["arm"] == "team")
    table = tvs.summarize(rows)
    assert table["all"]["single"]["first_valid_s"] == 40.0 and table["all"]["team"]["first_valid_s"] == 200.0
    times = tvs.valid_times(rows)
    assert times["single"] == {"first_valid_s": 40.0, "end_s": 100.0, "earlier": 1}
    assert times["delegated"] == {"first_valid_s": None, "end_s": None, "earlier": 0}
    assert "| single | 40.0 | 100.0 | 1 |" in tvs.render_valid_times(times)
    plan_text = tvs.render_plan(tvs.plan(budget_of=BUDGETS, tasks=["01_invoice_rounding"]), "m")
    assert "an engine restart at 40%, then resume" in plan_text and "stopped at 40%, then continue" in plan_text
