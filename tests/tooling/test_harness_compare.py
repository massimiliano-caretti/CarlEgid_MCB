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
