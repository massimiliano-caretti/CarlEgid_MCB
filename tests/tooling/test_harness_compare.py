"""
The paired comparison protocol of the harness profiles (scripts/bench/harness_compare.py, scripts/bench/paired_stats.py)
with fake runs only: no model, no GPU, no engine.

  - the statistics against hand-computed values (Wilson, exact McNemar, Holm) and the bootstrap on known effects;
  - the plan: stratified, deterministic split; every seed runs every arm; commands carry the plan tags;
  - the report: identical arms -> "no significant difference"; a large effect -> significant; infra rows apart;
    a changed environment -> NOT COMPARABLE; unfrozen or peeked held-out -> no verdict; dev -> never a verdict.
"""

from __future__ import annotations

import json
import random

import pytest

from tests.support.script_folders import add_script_folders

add_script_folders("bench")

import harness_compare as hc  # noqa: E402
import harness_compare_run as hcr  # noqa: E402
import paired_stats as ps  # noqa: E402

ENV = {"harness": {"hash": "h1", "settings": "s1", "instruction_packs": "p1", "system_prompt": "sp",
                   "git_commit": "c1"}, "hardware": {"id": "hw1"}, "model_digest": "d1", "ollama_version": "0.12",
       "resolved_model": "m:30b"}


def test_wilson_and_mcnemar_by_hand():
    lo, hi = ps.wilson(8, 10)
    assert lo == pytest.approx(0.4902, abs=1e-3) and hi == pytest.approx(0.9433, abs=1e-3)
    assert ps.wilson(0, 0) == (None, None)
    assert ps.mcnemar_exact(0, 0) == 1.0
    assert ps.mcnemar_exact(0, 6) == pytest.approx(2 / 64)               # 2 x (1/2)^6
    assert ps.mcnemar_exact(1, 9) == pytest.approx(2 * 11 / 1024)
    assert ps.holm([0.01, 0.04, 0.03]) == pytest.approx([0.03, 0.06, 0.06])


def units(passes: dict[str, list[bool]], seconds: float = 100.0, jitter: random.Random | None = None) -> ps.Units:
    return {(task, seed + 1): {"passed": ok, "seconds": seconds * (1 + (jitter.random() / 10 if jitter else 0))}
            for task, outcomes in passes.items() for seed, ok in enumerate(outcomes)}


def test_bootstrap_identical_arms_include_no_effect():
    rng = random.Random(1)
    passes = {f"t{i}": [rng.random() < 0.6 for _ in range(3)] for i in range(20)}
    boot = ps.paired_bootstrap(units(passes), units(passes), samples=500)
    assert boot["pass_diff"] == 0 and boot["pass_diff_lo"] == 0 and boot["pass_diff_hi"] == 0
    assert boot["time_ratio"] == pytest.approx(1.0) and boot["tasks"] == 20 and boot["units"] == 60
    assert ps.verdict_of(boot["pass_diff_lo"], boot["pass_diff_hi"], 0.0) == "no significant difference"


def test_bootstrap_sees_a_large_effect_and_the_time_ratio():
    a = units({f"t{i}": [False, False] for i in range(20)}, seconds=100)
    b = units({f"t{i}": [True, True] for i in range(20)}, seconds=50)
    boot = ps.paired_bootstrap(a, b, samples=500)
    assert boot["pass_diff"] == 1.0 and boot["pass_diff_lo"] > 0
    assert boot["time_ratio"] == pytest.approx(0.5) and boot["cost_ratio"] is None   # a has no pass: no cost
    assert ps.discordant(a, b) == (0, 20)


def test_cost_per_pass_counts_the_failed_attempts():
    arm = units({"t1": [True, False], "t2": [False, False]}, seconds=10)
    assert ps.cost_per_pass(arm, sorted(arm)) == 40.0


TASKS = [(f"micro/{i:02d}", "bugfix" if i < 6 else "feature") for i in range(10)]


def test_the_split_is_stratified_deterministic_and_disjoint():
    one, two = hc.split_tasks(TASKS, 0.5, 7), hc.split_tasks(TASKS, 0.5, 7)
    assert one == two and not set(one["dev"]) & set(one["heldout"])
    assert len(one["heldout"]) == 5 and sorted(one["dev"] + one["heldout"]) == [k for k, _ in TASKS]
    held = set(one["heldout"])
    assert sum(1 for k, c in TASKS if c == "bugfix" and k in held) == 3
    assert sum(1 for k, c in TASKS if c == "feature" and k in held) == 2
    assert hc.split_tasks(TASKS, 0.5, 8) != one                    # another split seed, another split


def test_every_seed_runs_every_arm_and_the_commands_are_tagged():
    plan = hc.make_plan("hc", TASKS, ["minimal", "lean", "full"], 3, 0.5, 0,
                        {"suite": "micro", "model": "m:30b", "effort": "normal", "verification": None,
                         "timeout_scale": 1.0})
    for seed in (1, 2, 3):
        assert sorted(b["arm"] for b in plan["blocks"] if b["seed"] == seed) == ["full", "lean", "minimal"]
    lines = hc.commands(plan, "heldout")
    assert len(lines) == 9
    minimal = next(line for line in lines if "--plan-arm minimal" in line)
    assert "--minimal" in minimal and "--model m:30b" in minimal and "--plan hc" in minimal
    assert all(f"--task {k}" in minimal for k in plan["tasks"]["heldout"])
    assert not any(f"--task {k}" in minimal for k in plan["tasks"]["dev"])
    assert "--harness-profile lean" in next(line for line in lines if "--plan-arm lean" in line)


def make_plan(frozen=True):
    plan = hc.make_plan("hc", [(f"v2/{i:02d}", "c") for i in range(24)], ["minimal", "lean", "full"], 2, 0.5, 0,
                        {"suite": "v2", "model": "m:30b", "effort": "normal", "verification": None,
                         "timeout_scale": 1.0})
    if frozen:
        plan["frozen"] = {"harness": "h1", "settings": "s1", "git_commit": "c1", "model": "m:30b",
                          "model_digest": "d1", "ollama_version": "0.12", "hardware": "hw1", "at": "20261101_000000"}
    return plan


def rows_for(plan, outcome, split="heldout", run="20261102_000000", seconds=lambda arm, task: 100.0, env=ENV):
    rows = []
    for block in plan["blocks"]:
        for task in plan["tasks"][split]:
            rows.append({"task": task, "category": "c", "passed": outcome(block["arm"], task, block["seed"]),
                         "seconds": seconds(block["arm"], task), "run": run, "prompt_tokens": 1000,
                         "output_tokens": 100, "phases": {"seconds": {"generation": 60.0, "prefill": 10.0}},
                         "plan": {"id": plan["name"], "arm": block["arm"], "seed": block["seed"]}, **env})
    return rows


def test_identical_arms_report_no_significant_difference():
    plan = make_plan()
    same = lambda arm, task, seed: int(task[-2:]) % 3 != 0             # noqa: E731  (the same outcome for every arm)
    result = hc.compare(plan, rows_for(plan, same), samples=400)
    assert result["withheld"] == [] and result["environment_problems"] == []
    for pair in result["pairs"]:
        assert pair["pass_verdict"].startswith("no significant difference")
        assert pair["time_verdict"] == "no significant difference"
    text = hc.format_report(result)
    assert "no significant difference" in text and "No verdict" not in text
    assert result["arms"]["full"]["phase_s_per_accepted"]["generation"] > 60


def test_a_large_effect_is_significant_and_faster():
    plan = make_plan()
    outcome = lambda arm, task, seed: arm != "minimal"                 # noqa: E731
    seconds = lambda arm, task: 300.0 if arm == "minimal" else 100.0   # noqa: E731
    result = hc.compare(plan, rows_for(plan, outcome, seconds=seconds), samples=400)
    pair = next(p for p in result["pairs"] if p["a"] == "minimal" and p["b"] == "lean")
    assert pair["pass_verdict"] == "better" and pair["mcnemar_p_holm"] < 0.05
    assert pair["time_verdict"] == "better"
    assert result["arms"]["minimal"]["cost_per_accepted_s"] is None
    same = next(p for p in result["pairs"] if p["a"] == "lean" and p["b"] == "full")
    assert same["pass_verdict"].startswith("no significant difference")


def test_infrastructure_failures_are_counted_apart():
    plan = make_plan()
    rows = rows_for(plan, lambda arm, task, seed: True)
    rows[0]["check_not_run"] = True
    rows[1]["skipped"] = "missing toolchain"
    result = hc.compare(plan, rows, samples=200)
    arm = rows[0]["plan"]["arm"]
    assert result["arms"][arm]["infra"] + result["arms"][arm]["skipped"] == 2
    assert result["arms"][arm]["units"] == len(plan["tasks"]["heldout"]) * 2 - 2


def test_a_changed_environment_is_not_comparable():
    plan = make_plan()
    rows = rows_for(plan, lambda arm, task, seed: True)
    for row in rows:
        if row["plan"]["arm"] == "lean":
            row["harness"] = {**row["harness"], "settings": "s2"}
    result = hc.compare(plan, rows, samples=200)
    assert any("settings" in p for p in result["environment_problems"])
    assert "NOT COMPARABLE" in hc.format_report(result)
    drifted = hc.compare(plan, rows_for(plan, lambda *a: True, env={**ENV, "model_digest": "d2"}), samples=200)
    assert any("frozen manifest" in p for p in drifted["environment_problems"])


def test_no_verdict_before_the_freeze_on_peeked_rows_and_on_dev():
    unfrozen = make_plan(frozen=False)
    assert hc.compare(unfrozen, rows_for(unfrozen, lambda *a: True), samples=200)["withheld"]
    plan = make_plan()
    early = hc.compare(plan, rows_for(plan, lambda *a: True, run="20261031_000000"), samples=200)
    assert early["peeked"] and any("before the freeze" in w for w in early["withheld"])
    dev = hc.compare(plan, rows_for(plan, lambda *a: True, split="dev"), split="dev", samples=200)
    assert any("development" in w for w in dev["withheld"])
    assert "(not a decision)" in hc.format_report(dev)


def test_the_command_line_plan_freeze_report(tmp_path, monkeypatch, capsys):
    import coding_bench_tasks

    fake = [type("T", (), {"key": k, "category": c})() for k, c in TASKS]
    monkeypatch.setattr(coding_bench_tasks, "load_tasks", lambda suite, selectors, category: fake)
    base = ["--dir", str(tmp_path)]
    assert hc.main(base + ["plan", "--name", "hc", "--model", "m:30b", "--seeds", "2"]) == 0
    assert "--plan-arm" in capsys.readouterr().out
    with pytest.raises(SystemExit):
        hc.main(base + ["plan", "--name", "hc", "--model", "m:30b"])               # never rewritten
    env = {"harness": "h1", "model": "m:30b", "at": "20261101_000000"}
    assert hc.main(base + ["freeze", "--name", "hc"], live=lambda model: env) == 0
    plan = json.loads((tmp_path / "hc" / "plan.json").read_text())
    assert plan["frozen"] == env
    results = tmp_path / "results.jsonl"
    results.write_text("\n".join(json.dumps(r) for r in rows_for(plan, lambda *a: True)) + "\nnot json\n")
    out = tmp_path / "report.md"
    assert hc.main(base + ["report", "--name", "hc", "--results", str(results), "--samples", "200", "--out", str(out),
                           "--json", str(tmp_path / "r.json")]) == 0
    assert "Harness comparison hc" in out.read_text() and json.loads((tmp_path / "r.json").read_text())["pairs"]


def test_the_environment_manifest_from_fake_probes():
    manifest = hc.environment("m:30b", lambda: {"hash": "h", "settings": "s", "git_commit": "c"},
                              lambda: {"id": "hw", "cpu": "x"}, lambda model: {"model_digest": "d",
                                                                               "ollama_version": "v"})
    assert manifest["harness"] == "h" and manifest["hardware"] == "hw" and manifest["model_digest"] == "d"
    assert manifest["python"] and manifest["at"]


# -- power: the suite size and the margin -------------------------------------------------------------------------

def test_power_by_hand():
    # 7 tasks, one seed, no noise, b solves half the tasks a fails: significant only with >= 6 one-way discordant tasks
    assert ps.min_discordant(7, 0.05, 1) == 6 and ps.min_discordant(8, 0.05, 3) == 7
    assert ps.min_discordant(4, 0.05, 1) is None                       # 2 x (1/2)^4 = 0.125: never significant
    assert ps.mcnemar_power(7, 1, 0.5, base=0.5, flip=0.0, comparisons=1) == pytest.approx(8 / 128)
    assert ps.seed_outcome(2, 0.1, True) == pytest.approx((0.81, 0.18, 0.01))
    assert ps.seed_outcome(3, 0.1, False)[1] == 0                      # an odd number of seeds never ties
    assert ps.interval_half_width(18, 1, flip=0.1) == pytest.approx(1.96 * 0.1, abs=1e-3)   # sd sqrt(0.18), / sqrt(18)
    assert ps.equivalence_margin(18, 1, flip=0.1) == pytest.approx((1.96 + 1.2816) * 0.1, abs=1e-3)
    with pytest.raises(ValueError):
        ps.discordant_probabilities(0.9, 0.2, 1, 0.1)                  # 110 % of the tasks


def test_power_matches_a_simulation_of_the_reports_test():
    """The exact power equals the share of simulated runs that the report's own McNemar (discordant(), Holm's
    strictest step) calls better, with the tie rule of two seeds."""
    tasks, seeds, base, delta, flip, harm, comparisons = 16, 2, 0.4, 0.4, 0.1, 0.05, 3
    rng, hits, runs = random.Random(3), 0, 1500
    cells = [((True, True), base - harm), ((False, True), delta + harm), ((True, False), harm),
             ((False, False), 1 - base - delta - harm)]
    for _ in range(runs):
        a: ps.Units = {}
        b: ps.Units = {}
        for task in range(tasks):
            (true_a, true_b), = rng.choices([c for c, _ in cells], weights=[w for _, w in cells])
            for seed in range(seeds):
                a[(f"t{task}", seed)] = {"passed": true_a != (rng.random() < flip), "seconds": 1.0}
                b[(f"t{task}", seed)] = {"passed": true_b != (rng.random() < flip), "seconds": 1.0}
        only_a, only_b = ps.discordant(a, b)
        hits += only_b > only_a and comparisons * ps.mcnemar_exact(only_a, only_b) < 0.05
    exact = ps.mcnemar_power(tasks, seeds, delta, base, flip, harm, 0.05, comparisons)
    assert abs(hits / runs - exact) < 0.04


def test_more_tasks_detect_smaller_differences():
    assert ps.min_detectable_difference(8, 2, comparisons=3) is None   # micro: no verdict whatever the effect
    big, bigger = ps.min_detectable_difference(32, 3, comparisons=3), ps.min_detectable_difference(64, 3, comparisons=3)
    assert big is not None and bigger is not None and bigger < big
    assert ps.equivalence_margin(32, 2) < ps.equivalence_margin(16, 2) < ps.equivalence_margin(16, 1)
    rows = ps.power_table([8, 32], [2], comparisons=3)
    assert ps.chosen_size(rows, 0.20)["tasks"] == 32 and ps.chosen_size(rows, 0.05) is None


def test_the_power_command_line(tmp_path, capsys):
    out = tmp_path / "power.json"
    assert hc.main(["power", "--tasks", "8,32", "--seeds", "2", "--margin", "0.2", "--json", str(out)]) == 0
    text = capsys.readouterr().out
    assert "| 8 | 2 | 16 | 7 | none up to the largest possible |" in text and "32 tasks x 2 seeds" in text
    saved = json.loads(out.read_text())
    assert saved["chosen"]["tasks"] == 32 and saved["settings"]["comparisons"] == 3
    with pytest.raises(SystemExit):
        hc.main(["power", "--flip", "0.6"])


# -- the agent-switch arms ------------------------------------------------------------------------------------------

SWITCH_ARMS = ["ledger_off", "evidence_ledger", "task_ledger", "debug_gate"]


def test_the_switch_arms_change_one_thing_each_and_compare_with_the_control_only():
    plan = hc.make_plan("sw", TASKS[:8], SWITCH_ARMS, 2, 1.0, 0,
                        {"suite": "micro", "model": "qwen3.5:9b", "effort": "normal", "verification": None,
                         "timeout_scale": 1.0}, control="ledger_off")
    assert plan["tasks"]["dev"] == [] and len(plan["tasks"]["heldout"]) == 8 and hc.commands(plan, "dev") == []
    lines = hc.commands(plan, "heldout")
    assert len(lines) == 8 and all("--harness-profile full" in line for line in lines)
    gate = next(line for line in lines if "--plan-arm debug_gate" in line)
    assert "--evidence-ledger off --task-ledger off --debug-experiment-gate note" in gate
    task = next(line for line in lines if "--plan-arm task_ledger" in line)
    assert "--evidence-ledger off --task-ledger on --debug-experiment-gate off" in task
    plan["frozen"] = {"harness": "h1", "settings": "s1", "git_commit": "c1", "model": "m:30b", "model_digest": "d1",
                      "ollama_version": "0.12", "hardware": "hw1", "at": "20261101_000000"}
    rows = rows_for(plan, lambda arm, task, seed: arm != "task_ledger" or seed == 1)
    for row in rows:
        row["switch_activity"] = {"task_ledger_entries": 3} if row["plan"]["arm"] == "task_ledger" else {}
    result = hc.compare(plan, rows, samples=200)
    assert [(p["a"], p["b"]) for p in result["pairs"]] == [("ledger_off", arm) for arm in SWITCH_ARMS[1:]]
    assert result["decision_confidence"] == pytest.approx(1 - 0.05 / 3, abs=1e-4)
    assert result["arms"]["task_ledger"]["switch_acted"] == 16 and result["arms"]["ledger_off"]["switch_acted"] == 0
    assert "task_ledger 16/16" in hc.format_report(result)


def test_the_bench_sends_the_switches_and_records_what_they_did():
    import coding_bench_cli
    from coding_bench_turns import switch_activity

    parser = coding_bench_cli.build_parser()
    args = parser.parse_args(["--evidence-ledger", "off", "--task-ledger", "on", "--debug-experiment-gate", "note",
                              "--plan", "sw", "--plan-arm", "debug_gate", "--plan-seed", "1"])
    assert coding_bench_cli.turn_switches(args) == {"evidence_ledger": False, "task_ledger": True,
                                                    "debug_experiment_gate": "note"}
    assert coding_bench_cli.turn_switches(parser.parse_args([])) == {}
    for arm in SWITCH_ARMS:                                            # every arm's flags parse
        parser.parse_args(hc.ARM_FLAGS[arm] + ["--plan-arm", arm])
    state = {"ledger": {"entries": [{}, {}]}, "debug_board": {"experiments": [{}], "notes_given": ["x"]}}
    decisions = [{"type": "evidence", "entries": ["a", "b", "c"]}]
    assert switch_activity(state, decisions) == {"task_ledger_entries": 2, "debug_experiments": 1,
                                                 "debug_gate_notes": 1, "evidence_claims": 3}
    assert switch_activity({}, []) == {}


# -- run: the blocks one task at a time on a staging engine ----------------------------------------------------------

def run_plan_fixture(tmp_path, seeds=2):
    plan = hc.make_plan("sw", TASKS[:3], ["ledger_off", "task_ledger"], seeds, 1.0, 0,
                        {"suite": "micro", "model": "qwen3.5:9b", "effort": "normal", "verification": None,
                         "timeout_scale": 1.0, "engine": "http://127.0.0.1:8783",
                         "results_dir": str(tmp_path / "bench")}, control="ledger_off")
    plan["frozen"] = {"harness": "h1", "at": "20261101_000000"}
    return plan, hc.results_path(plan)


class FakeBench:
    """run_coding_bench.py as run_plan sees it: one row per call, a virtual clock (a task = 60 s)."""

    def __init__(self, results, row=lambda arm, task, seed: {"passed": True}, chat_during=()):
        self.results, self.row, self.chat_during = results, row, set(chat_during)
        self.calls, self.now, self.stops = [], 0.0, 0

    def runner(self, args, interrupt):
        value = lambda flag: args[args.index(flag) + 1]                # noqa: E731
        task, arm, seed = value("--task"), value("--plan-arm"), int(value("--plan-seed"))
        self.calls.append((arm, seed, task, args))
        self.now += 60
        if (arm, seed, task) in self.chat_during:
            self.chat_during.discard((arm, seed, task))
            return None                                                 # a live chat started: stopped
        row = self.row(arm, task, seed)
        if row is not None:
            self.results.parent.mkdir(parents=True, exist_ok=True)
            with self.results.open("a") as handle:
                handle.write(json.dumps({"task": task, "seconds": 60, "run": f"r{len(self.calls):03d}",
                                         "plan": {"id": "sw", "arm": arm, "seed": seed}, **row}) + "\n")
        return 0

    def run(self, plan, active=lambda: [], **options):
        def stop():
            self.stops += 1

        def sleep(seconds):
            self.now += seconds

        settings = {"max_minutes": 600, "max_wait_s": 1800, "retries": 1, "dry_run": False, **options}
        return hcr.run_plan(plan, "heldout", self.results, runner=self.runner, active=active, stop=stop,
                           clock=lambda: self.now, sleep=sleep, say=lambda text: None, **settings)


def test_run_does_every_unit_once_on_the_staging_engine_and_resumes(tmp_path):
    plan, results = run_plan_fixture(tmp_path)
    bench = FakeBench(results)
    assert bench.run(plan) == 0 and len(bench.calls) == 12
    assert [(arm, seed) for arm, seed, _, _ in bench.calls[::3]] == [(b["arm"], b["seed"]) for b in plan["blocks"]]
    args = bench.calls[0][3]
    assert args.count("--task") == 1 and "--engine" in args and "http://127.0.0.1:8783" in args
    assert args[args.index("--results-dir") + 1] == str(tmp_path / "bench")
    again = FakeBench(results)
    assert again.run(plan) == 0 and again.calls == []                   # resumable: nothing graded runs twice


def test_run_stops_at_the_time_cap_and_the_same_command_resumes(tmp_path):
    plan, results = run_plan_fixture(tmp_path)
    bench = FakeBench(results)
    assert bench.run(plan, max_minutes=3) == hcr.RUN_TIME_CAP and len(bench.calls) == 3
    rest = FakeBench(results)
    assert rest.run(plan) == 0 and len(rest.calls) == 9


def test_run_yields_to_the_owners_chats(tmp_path):
    plan, results = run_plan_fixture(tmp_path)
    polls = iter([["chat"], ["chat"]])
    first = plan["blocks"][0]
    bench = FakeBench(results, chat_during={(first["arm"], first["seed"], TASKS[1][0])})
    assert bench.run(plan, active=lambda: next(polls, [])) == 0
    assert bench.now >= 2 * hcr.WAIT_POLL_S and bench.stops == 1        # waited, then stopped the staging turn once
    assert len(bench.calls) == 13 and len(hc.load_rows(results)) == 12  # the stopped task ran again
    plan2, results2 = run_plan_fixture(tmp_path / "busy")
    busy = FakeBench(results2)
    assert busy.run(plan2, active=lambda: ["chat"], max_wait_s=60) == hcr.RUN_LIVE_CHAT and busy.calls == []


def test_run_retries_infrastructure_failures_then_gives_up(tmp_path):
    plan, results = run_plan_fixture(tmp_path, seeds=1)
    broken, silent = TASKS[0][0], TASKS[1][0]
    bench = FakeBench(results, row=lambda arm, task, seed: {"invalid": True} if task == broken else
                      (None if task == silent else {"passed": True}))  # silent: the bench left no row at all
    assert bench.run(plan, retries=1) == 0
    per_task = {task: sum(1 for _, _, t, _ in bench.calls if t == task) for task, _ in TASKS[:3]}
    assert per_task == {broken: 4, silent: 4, TASKS[2][0]: 2}           # 2 arms x (1 + 1 retry)
    plan2, results2 = run_plan_fixture(tmp_path / "refused")
    refused = FakeBench(results2)
    refused.runner = lambda args, interrupt: hcr.RUN_REFUSED
    assert refused.run(plan2) == hcr.RUN_REFUSED


def test_run_dry_run_lists_each_block_and_sends_no_turn(tmp_path):
    plan, results = run_plan_fixture(tmp_path)
    seen = []
    code = hcr.run_plan(plan, "heldout", results, runner=lambda args, interrupt: seen.append(args) or 0,
                       active=lambda: pytest.fail("a dry run never asks the live CarlEgid"), stop=lambda: None,
                       clock=lambda: 0.0, sleep=lambda s: None, max_minutes=1, max_wait_s=1, retries=1, dry_run=True,
                       say=lambda text: None)
    assert code == 0 and len(seen) == 4 and all(a[-1] == "--list" and a.count("--task") == 3 for a in seen)


def test_the_run_command_needs_a_staging_engine_and_a_frozen_plan(tmp_path, monkeypatch, capsys):
    import coding_bench_tasks

    fake = [type("T", (), {"key": k, "category": c})() for k, c in TASKS[:3]]
    monkeypatch.setattr(coding_bench_tasks, "load_tasks", lambda suite, selectors, category: fake)
    base = ["--dir", str(tmp_path)]
    make = ["plan", "--model", "qwen3.5:9b", "--seeds", "1", "--heldout-share", "1", "--arms",
            "ledger_off,debug_gate", "--control", "ledger_off"]
    assert hc.main(base + make + ["--name", "bare"]) == 0
    assert "Nothing to tune" in capsys.readouterr().out
    with pytest.raises(SystemExit):
        hc.main(base + ["run", "--name", "bare", "--dry-run"])          # no --engine / --results-dir
    assert hc.main(base + make + ["--name", "live", "--engine", "https://127.0.0.1:8780", "--results-dir",
                                  str(tmp_path / "b")]) == 0
    with pytest.raises(SystemExit):
        hc.main(base + ["run", "--name", "live", "--dry-run"])          # the owner's CarlEgid: refused
    assert hc.main(base + make + ["--name", "st", "--engine", "http://127.0.0.1:8783", "--results-dir",
                                  str(tmp_path / "b")]) == 0
    with pytest.raises(SystemExit):
        hc.main(base + ["run", "--name", "st"])                         # not frozen
    calls = []
    monkeypatch.setattr(hcr, "bench_runner", lambda args, interrupt: calls.append(args) or 0)
    assert hc.main(base + ["run", "--name", "st", "--dry-run"]) == 0 and len(calls) == 2
    assert any("--debug-experiment-gate" in args and "note" in args for args in calls)


def test_the_seed_noise_estimate():
    assert ps.seed_flip(units({"a": [True, True], "b": [False, False]})) == (0.0, 2)
    assert ps.seed_flip(units({"a": [True]})) == (None, 0)
    # 18 % of the tasks split over two seeds: 2 f (1 - f) = 0.18 -> f = 0.1
    passes = {f"t{i}": [True, False] if i < 18 else [True, True] for i in range(100)}
    assert ps.seed_flip(units(passes))[0] == pytest.approx(0.1, abs=1e-6)
