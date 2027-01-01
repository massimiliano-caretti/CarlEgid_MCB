"""
Several settings in one coding run (scripts/bench/coding_vs_openhands_design.py, _effects.py, eval/plans/ca0-four.yaml),
with fakes only (no GPU, no model, no staging copy):
  - the plan: valid, within the owner's 240 minutes at the very most, its tasks dealt again from its own seed and past
    results, every setting on and off in all 16 tasks, the order balanced inside each block, the rematch's base settings;
  - a broken design is refused naming what is wrong; options that would cut it are refused;
  - the analysis: planted effects recovered, a dead setting not, a missing run "not measured" (never 0), a block with
    none measured leaves nothing estimable; the exact sign-flip interval covers as it says;
  - the decision rule, case by case;
  - the run end to end: steps, restarts, record; stopped by its own limit; resumed;
  - the bench's ollama.keep_alive (10m) is part of a CarlEgid arm's identity.
"""

from __future__ import annotations

import copy
import importlib
import json
import random
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from engine.domains.science.chemistry.stats import StatsError
from engine.maintenance.evaluation import plans, stats
from tests.support.script_folders import add_script_folders
from tests.tooling import test_bench_arm_reuse as arm_reuse

add_script_folders("bench")
campaign = importlib.import_module("coding_vs_openhands")
designs = importlib.import_module("coding_vs_openhands_design")
effects = importlib.import_module("coding_vs_openhands_effects")
state_module = importlib.import_module("coding_vs_openhands_state")

LETTERS = {"D": "d", "P": "p", "T": "t", "C": "c"}


@pytest.fixture()
def plan() -> dict:
    return plans.load("ca0-four")


def _on(arm: str, name: str) -> bool:
    return arm != "carlegid_off" and LETTERS[name] in arm.removeprefix("carlegid_")


def _rows(plan: dict, planted: dict[str, dict[str, float]], noise: float = 0.0, seed: int = 1) -> dict:
    """Every run's row: a level per task, plus each setting's planted effect in the arms that have it on."""
    draw, rows = random.Random(seed), {}
    for block in plan["design"]["blocks"]:
        for task in block["tasks"]:
            level = {"seconds": draw.uniform(100, 280), "generated": draw.uniform(3000, 7000)}
            for arm in block["arms"]:
                got = {key: base + draw.gauss(0, noise * base) + sum(
                    size.get(key, 0) for name, size in planted.items() if _on(arm, name)) for key, base in level.items()}
                rows.setdefault(arm, {})[task] = {"passed": True, "false_done": False, "seconds": got["seconds"],
                                                  "call_times": {"generated": got["generated"], "eval_s": 100.0}}
    return rows


# --------------------------------------------------------------------------- #
# The plan
# --------------------------------------------------------------------------- #

def test_the_plan_fits_the_owners_240_minutes_and_changes_only_the_four_settings(plan):
    assert plans.problems(plan, "ca0-four") == [] and campaign.plan_problems(plan) == []
    found = campaign.estimate(plan)
    assert found["restarts"] == 11 and found["caps_only_s"] == 32 * 300
    assert found["longest_s"] == 240 + 32 * (300 + 120) + 11 * 60 == 239 * 60 <= campaign.plan_limit_s(plan) == 240 * 60
    text = campaign.format_estimate(found)
    assert "the owner's 4 h limit" in text and "the very longest run fits (a design runs whole" in text
    assert "openhands" not in plan["conditions"] and not campaign.plan_reuse(plan)
    rematch = plans.load("ca0-rematch")
    assert campaign.plan_sets(plan) == campaign.plan_sets(rematch)
    assert set(plan["stopping"]["task_order"]) < set(rematch["stopping"]["task_order"])
    keys = {factor["key"]: factor["on_value"] for factor in plan["design"]["factors"].values()}
    for other in ("ca0-diet", "ca0-safeproof", "ca0-thinkcarry", "ca0-cutnote"):                 # the exact values
        added = set(campaign.plan_sets(plans.load(other))) - set(campaign.plan_sets(rematch))
        key, _, value = added.pop().partition("=")
        assert not added and keys.pop(key) == value
    assert keys == {}


def test_every_setting_is_on_and_off_in_every_task_and_the_order_is_balanced_in_each_block(plan):
    columns = designs.signs(plan)
    assert sorted(map(tuple, zip(*columns.values()))) == sorted([(-1, -1, -1, -1), (1, 1, -1, -1), (1, -1, 1, -1),
                                                                 (1, -1, -1, 1)])
    steps = campaign.plan_steps(plan, campaign.plan_arms(plan))
    for block, parts in zip(plan["design"]["blocks"], steps):
        first = {}
        for arm, tasks in parts:
            for task in tasks:
                first.setdefault(task, arm)
        assert sorted(first.values()) == sorted(block["arms"] * 2)                 # two tasks start with each arm
        ran = sorted((task, arm) for arm, tasks in parts for task in tasks)
        assert ran == sorted((task, arm) for task in block["tasks"] for arm in block["arms"])       # each pair once
        for name in columns:
            assert _on(block["arms"][0], name) != _on(block["arms"][1], name)


def test_the_tasks_were_dealt_by_the_seed_in_the_plan(plan):
    given = plan["design"]["assignment"]
    dealt = designs.balanced_blocks(given["kinds"], given["past"], given["seed"])
    assert dealt == [block["tasks"] for block in plan["design"]["blocks"]]
    resolved = [sum(given["past"][task][0] for task in block) for block in dealt]
    assert max(resolved) - min(resolved) <= 2                                        # of 20 past runs per block
    with pytest.raises(ValueError, match="one task per block"):
        designs.balanced_blocks({"a": ["1", "2"], "b": ["3"]}, {}, 1)


def test_a_broken_design_is_refused_naming_what_is_wrong(plan):
    def broken(change) -> str:
        other = copy.deepcopy(plan)
        change(other)
        return " ".join(campaign.plan_problems(other))

    arms = plan["frozen"]["carlegid_arms"]
    assert "not on in one of" in broken(lambda p: p["frozen"]["carlegid_arms"].update(
        carlegid_dptc=[*arms["carlegid_dptc"][:3], 'agent.cut_call_note="off"']))
    assert "D and P are not orthogonal" in broken(lambda p: p["frozen"]["carlegid_arms"].update(
        carlegid_dt=arms["carlegid_dp"], carlegid_pc=arms["carlegid_tc"], carlegid_dc=arms["carlegid_dp"],
        carlegid_pt=arms["carlegid_tc"]))
    assert "same even number" in broken(lambda p: p["design"]["blocks"][0]["tasks"].pop())
    assert "stopping.task_order" in broken(lambda p: p["stopping"]["task_order"].reverse())
    assert "stopping.blocks" in broken(lambda p: p["stopping"].update(blocks=[8, 16]))
    assert "exactly one block" in broken(lambda p: p["design"]["blocks"].pop())
    assert "design: {kind" in broken(lambda p: p["design"].update(kind="other"))
    assert "thresholds" in broken(lambda p: p["thresholds"].pop("min_pairs"))
    assert "no reused arm" in broken(lambda p: p.update(reuse_arms={"carlegid_off": "ca0-rematch"}))
    assert "needs a design" in broken(lambda p: p.pop("design"))
    assert "the very longest run is 239 min" in broken(lambda p: p["stopping"].update(max_minutes=200))
    assert "at most the owner's" in broken(lambda p: p["stopping"].update(max_minutes=1000))


def test_options_that_would_cut_the_design_are_refused(plan, capsys):
    for option in (["--max-tasks", "8"], ["--smoke", "01_invoice_rounding"], ["--reuse", "carlegid_off=x.json"],
                   ["--live", "carlegid_off"]):
        assert campaign.main(["--plan", "ca0-four", "--dry-run", *option]) == 2
        assert f"refused: {option[0]}: plan ca0-four is a fold_over design" in capsys.readouterr().out
    with pytest.raises(ValueError, match="--max-tasks"):
        campaign.first_tasks(plan, 8)
    assert designs.refusal(plans.load("ca0-rematch"), max_tasks=4, smoke="x") == ""


# --------------------------------------------------------------------------- #
# The analysis
# --------------------------------------------------------------------------- #

def test_the_sign_flip_interval_is_exact():
    six = stats.sign_flip_mean([1, 1, 1, 1, 1, 1, 0, 0])
    assert six["p_value"] == pytest.approx(2 / 64) and six["ci"][0] > 0                     # McNemar's 6 to 0
    five = stats.sign_flip_mean([1, 1, 1, 1, 1, 0, 0, 0])
    assert five["p_value"] == pytest.approx(2 / 32) and five["ci"][0] <= 0
    assert stats.sign_flip_mean([1, 2, 3, 4, 5])["ci"] is None                         # 5 values: never 95 %
    assert stats.sign_flip_mean([2, 6], [1, 3])["estimate"] == 2.0
    for bad in ([], [1.0] * 21, [float("nan")]):
        with pytest.raises(StatsError):
            stats.sign_flip_mean(bad)
    draw = np.random.default_rng(7)                       # skewed sizes, unequal spreads: the coverage still holds
    held = [ci[0] <= 3.0 <= ci[1] for ci in (stats.sign_flip_mean(
        3.0 + draw.choice([-1, 1], 10) * draw.exponential(1, 10) * np.arange(1, 11), confidence=0.9)["ci"]
        for _ in range(600))]
    assert 0.86 < np.mean(held) < 0.94


def test_planted_effects_are_recovered_and_a_dead_setting_is_not(plan):
    planted = {"D": {"generated": -2500, "seconds": -10}, "T": {"seconds": -70}, "C": {"seconds": 60}}
    found = effects.analyse(plan, _rows(plan, planted))["settings"]
    exact = {name: {metric: item["effect"] for metric, item in found[name]["effects"].items()} for name in found}
    assert exact["D"] == {"resolved": 0, "generated_tokens": -2500, "seconds": -10, "false_done": 0}
    assert exact["T"]["seconds"] == -70 and exact["C"]["seconds"] == 60 and exact["P"]["seconds"] == 0
    noisy = [effects.analyse(plan, _rows(plan, {"D": {"generated": -2500}}, noise=0.08, seed=seed))["settings"]
             for seed in range(20)]
    assert sum(one["D"]["verdict"] == "candidate" for one in noisy) >= 18
    assert sum(one[name]["verdict"] in ("candidate", "harm") for one in noisy for name in "PTC") <= 3
    assert abs(np.mean([one["D"]["effects"]["generated_tokens"]["effect"] for one in noisy]) + 2500) < 200


def test_an_interaction_of_two_settings_does_not_move_the_main_effects(plan):
    rows = _rows(plan, {"D": {"seconds": -40}})
    for arm, tasks in rows.items():
        for row in tasks.values():
            row["seconds"] += 30 * (_on(arm, "D") == _on(arm, "P"))                         # D x P only
    found = effects.analyse(plan, rows)["settings"]
    assert found["D"]["effects"]["seconds"]["effect"] == -40 and found["P"]["effects"]["seconds"]["effect"] == 0


def test_a_missing_run_is_not_measured_never_zero(plan):
    rows = _rows(plan, {"D": {"generated": -2500}, "T": {"seconds": -70}})
    lost = plan["design"]["blocks"][1]["tasks"][0]
    del rows["carlegid_tc"][lost]                                     # one run never measured
    found = effects.analyse(plan, rows)
    tokens = found["settings"]["D"]["effects"]["generated_tokens"]
    assert tokens["pairs"] == 15 and tokens["not_measured"] == [lost]
    assert tokens["effect"] == -2500 and found["settings"]["T"]["effects"]["seconds"]["effect"] == -70     # still clear
    assert found["pairs"] == 15
    for task in plan["design"]["blocks"][1]["tasks"]:
        rows["carlegid_dp"].pop(task, None)                           # a whole block: nothing can be told apart
    gone = effects.analyse(plan, rows)["settings"]
    assert all(item["verdict"] == "not measured" and item["effects"]["seconds"]["effect"] is None
               for item in gone.values())
    assert "not measured" in effects.format_effects(effects.analyse(plan, rows))


def test_what_counts_as_measured():
    assert effects.value(None, "seconds") is None and effects.value({"seconds": 0}, "seconds") is None
    assert effects.value({"passed": False}, "generated_tokens") is None                     # no trace
    assert effects.value({"passed": False, "check_not_run": True}, "resolved") is None
    assert effects.value({"passed": False, "false_done": None}, "false_done") is None        # no claim check
    assert effects.value({"passed": False, "false_done": None, "timed_out": True}, "false_done") == 0.0      # no claim
    assert effects.value({"passed": False, "false_done": True}, "false_done") == 1.0


def test_the_decision_rule(plan):
    def item(effect, low, high, pairs=16) -> dict:
        return {"effect": effect, "ci": [low, high], "pairs": pairs}

    flat = {"resolved": item(0, -0.2, 0.2), "false_done": item(0, -0.2, 0.2), "seconds": item(-50, -90, -10)}

    def said(**change) -> str:
        return effects.verdict(plan, "seconds", {**flat, **change})["verdict"]

    assert said() == "candidate" and said(resolved=item(-0.0625, -0.3, 0.2)) == "candidate"           # one task lost
    assert said(resolved=item(-0.125, -0.4, 0.1)) == "not shown" == said(false_done=item(0.125, -0.1, 0.4))
    assert said(seconds=item(-50, -110, 10)) == "not shown" and said(seconds=item(50, 10, 90)) == "harm"
    assert said(resolved=item(-0.5, -0.8, -0.1)) == "harm" == said(false_done=item(0.5, 0.1, 0.8))
    assert said(resolved=item(0, -0.2, 0.2, pairs=11)) == "not measured" == said(seconds=item(None, 0, 0))
    assert effects.decision_confidence(plan) == pytest.approx(0.9875)
    wins = _rows(plan, {})                                 # 7 tasks won and none lost is not enough, 8 are
    for count, clear in ((7, False), (8, True)):
        for index, task in enumerate(plan["stopping"]["task_order"]):
            for arm in wins:
                if task in wins[arm]:
                    wins[arm][task]["passed"] = _on(arm, "D") or index >= count
        interval = effects.analyse(plan, wins)["settings"]["D"]["effects"]["resolved"]["ci"]
        assert (interval[0] > 0) is clear


# --------------------------------------------------------------------------- #
# The run, end to end (fakes)
# --------------------------------------------------------------------------- #

def _world(monkeypatch, tmp_path, plan, rows, *, lost=()):
    """test_bench_arm_reuse's fake world with a bench that writes `rows`; (seen, [(arm, tasks) in order])."""
    seen, ran = arm_reuse._fake_world(monkeypatch, tmp_path, {}), []

    def run_bench(command, *args, **kwargs):
        tasks = command[command.index("--suite") + 2:command.index("--results-dir")]
        label, root = command[command.index("--label") + 1], Path(command[command.index("--results-dir") + 1])
        arm = label.partition("-")[2]
        ran.append((arm, tasks))
        root.mkdir(parents=True, exist_ok=True)
        with (root / "results.jsonl").open("a", encoding="utf-8") as out:
            for task in tasks:
                row = rows[arm][task]
                skipped = {"skipped": "not measured (disturbed)", "not_measured": "disturbed"} if (arm, task) in lost \
                    else {}
                call = {"generated": row["call_times"]["generated"], "eval_s": 100.0}
                out.write(json.dumps({**row, "call_times": None, "timing": {"per_call": [call]}, "trace_files": 1,
                                      "label": label, "id": task, "final_text": "Done.", **skipped}) + "\n")
        return 0

    monkeypatch.setattr(campaign.staging, "run_bench", run_bench)
    return seen, ran


def _args(root: Path, **fields) -> SimpleNamespace:
    root.mkdir(parents=True, exist_ok=True)
    return SimpleNamespace(**{"root": root, "run": "r1", "smoke": "", "budget_s": None, "reuse": [], "live": [],
                              "resume": False, **fields})


def test_a_simulated_run_recovers_the_planted_effect_and_records_it(plan, monkeypatch, tmp_path):
    planted = _rows(plan, {"D": {"generated": -2500}, "T": {"seconds": -30}}, noise=0.05, seed=3)
    disturbed = ("carlegid_pc", plan["design"]["blocks"][2]["tasks"][1])
    seen, ran = _world(monkeypatch, tmp_path, plan, planted, lost=(disturbed,))
    services, lines = arm_reuse.FakeServices(), []
    assert campaign.run_campaign(_args(tmp_path / "run"), plan, services, lines.append) == 0
    assert ran == [step for block in campaign.plan_steps(plan, ()) for step in block] and len(ran) == 12
    assert [call[0] for call in services.calls] == ["start", "context", *["restart"] * 11]    # no proxy, no container
    summary = seen["records"]["r1"]["summary"]
    settings = summary["comparisons"]["settings"]
    assert settings["D"]["verdict"] == "candidate" and settings["D"]["effects"]["generated_tokens"]["ci"][1] < 0
    assert summary["thresholds_met"] == {name + "_candidate": settings[name]["verdict"] == "candidate" for name in "DPTC"}
    assert "not a win" in summary["comparisons"]["next_step"] and "held-out" in summary["comparisons"]["next_step"]
    assert summary["totals"]["carlegid_pc"] == {"resolved": 3, "measured": 3, "not_measured": 1}     # of its own 4 tasks
    assert summary["totals"]["carlegid_off"]["not_measured"] == 0
    assert summary["per_task"][disturbed[1]] == {"carlegid_dt": True, "carlegid_pc": None}
    assert summary["_run"]["complete"] is False and summary["_run"]["stopped_by"] == "maximum"
    assert summary["_run"]["runs_done"] == 16
    assert summary["arm_identity"]["carlegid_dp"]["task_order"] == plan["design"]["blocks"][1]["tasks"]
    assert seen["records"]["r1"]["models"] == {campaign.MODEL: "56671c2ab938"}
    assert any("D agent.decode_diet: CANDIDATE" in line for line in lines)
    assert state_module.read_state(tmp_path / "run")["phase"] == "recorded"


def test_a_run_never_starts_a_step_that_could_pass_its_limit(plan, monkeypatch, tmp_path):
    seen, ran = _world(monkeypatch, tmp_path, plan, _rows(plan, {}))
    clock = SimpleNamespace(now=0.0)
    monkeypatch.setattr(campaign, "time", SimpleNamespace(monotonic=lambda: clock.now, sleep=lambda s: None))
    write = campaign.staging.run_bench

    def slow(command, *args, **kwargs):
        clock.now += 40 * 60                                 # every step 40 minutes: waits and repeated tasks
        return write(command, *args, **kwargs)

    monkeypatch.setattr(campaign.staging, "run_bench", slow)
    lines: list[str] = []
    assert campaign.run_campaign(_args(tmp_path / "run"), plan, arm_reuse.FakeServices(), lines.append) == 0
    assert len(ran) == 6 and any("not started: it could end after the plan's 240 min" in line for line in lines)
    summary = seen["records"]["r1"]["summary"]
    assert summary["_run"]["stopped_by"] == "limit" and summary["_run"]["complete"] is False
    assert {item["verdict"] for item in summary["comparisons"]["settings"].values()} == {"not measured"}
    assert summary["per_task"][plan["stopping"]["task_order"][-1]] == {"carlegid_dc": None, "carlegid_pt": None}


def test_a_stopped_run_resumes_with_the_minutes_it_had_used(plan, monkeypatch, tmp_path):
    seen, ran = _world(monkeypatch, tmp_path, plan, _rows(plan, {}))
    root, steps = tmp_path / "run", [step for block in campaign.plan_steps(plan, ()) for step in block]
    (root / "bench").mkdir(parents=True)
    done = [(arm, task) for arm, tasks in steps[:2] for task in tasks][:-1]                 # stopped inside step 2
    (root / "bench" / "results.jsonl").write_text("".join(json.dumps(
        {"label": f"r1-{arm}", "id": task, "passed": True, "seconds": 80}) + "\n" for arm, task in done))
    state = {"plan": "ca0-four", "run": "r1", "commit": "abc123def456", "phase": "block 1: carlegid_dptc",
             "started": "2026-12-25T10:00:00", "updated": datetime.now().isoformat(timespec="seconds"), "used_s": 1200}
    (root / "state.json").write_text(json.dumps(state))
    assert 1200 <= state_module.used_s(root, state) < 1300 and state_module.used_s(root, {}) == 0
    assert campaign.run_campaign(_args(root, resume=True), plan, arm_reuse.FakeServices(), lambda line: None) == 0
    assert ran == [(steps[1][0], steps[1][1][-1:]), *steps[2:]]
    assert seen["records"]["r1"]["summary"]["_run"]["complete"] is True
    assert state_module.read_state(root)["used_s"] >= 1200


def test_the_benchs_keep_alive_makes_an_older_carlegid_arm_another_arm():
    assert 'ollama.keep_alive="10m"' in campaign.STAGING_SETS
    rematch = arm_reuse._cut("ca0-rematch")
    mine = arm_reuse._identity(rematch, "carlegid")
    older = {**mine, "sets": [item for item in mine["sets"] if not item.startswith("ollama.keep_alive")]}
    assert [text.partition(":")[0] for text in arm_reuse.reuse.differences(mine, older)] == ["sets"]
    openhands = arm_reuse._identity(rematch, "openhands")
    assert "sets" not in openhands                                          # OpenHands' arm is not touched
    tool = (campaign.ROOT / "scripts" / "dev" / "staging.py").read_text(encoding="utf-8")
    assert '"ollama": {"keep_alive": "2m"}' in tool                         # the staging tool's own default stays
