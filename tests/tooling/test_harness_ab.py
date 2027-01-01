"""
The harness A/B runner (scripts/eval/harness_ab*.py) with fake models only: no engine, no GPU, no harness.
The planner (budget fit, the same task subset for every arm, round-robin blocks, few model switches, optional
arms), the decision rule clause by clause, the guard, the traces' integrity check, and the dry-run pipeline end to
end on the virtual clock (hard stop, pause for a chat, an arm whose traces disagree).
"""

from __future__ import annotations

import json

import pytest

from tests.support.script_folders import add_script_folders

add_script_folders("eval", "bench")

import harness_ab as cli  # noqa: E402
import harness_ab_arms as arms_mod  # noqa: E402
import harness_ab_decision as decision  # noqa: E402
import harness_ab_planner as planner  # noqa: E402
from harness_ab_guard import ChatGuard, VirtualClock  # noqa: E402
from harness_ab_live import traced_steps  # noqa: E402

ARMS = arms_mod.catalogue()
BIG, TODAY = arms_mod.BIG_RESIDENCY, arms_mod.SMALL_RESIDENCY
SPEEDS = {BIG: planner.Speeds(90.0, 120.0, 6.0), TODAY: planner.Speeds(20.0, 800.0, 35.0)}
KEYS = [f"t{i:02d}" for i in range(12)]
MINUTES = {key: 4.0 for key in KEYS}


def required() -> list:
    return [ARMS[name] for name in ("A", "B", "C", "D")]


# --------------------------------------------------------------------------- the planner

def test_formula_against_hand_values():
    prior = planner.Prior(first_prompt=1200, new_prompt=600, output=60, steps=10, tool_s=2.0)
    speeds = planner.Speeds(load_s=0, prefill_tps=60.0, decode_tps=3.0)
    # 1200/60 + 10 * (600/60 + 60/3 + 2) = 20 + 10 * 32 = 340
    assert planner.formula_seconds(prior, speeds) == pytest.approx(340.0)
    assert planner.formula_seconds(prior, speeds, size=2.0) == pytest.approx(20 + 640)


def test_estimator_moves_to_measured_times():
    estimator = planner.Estimator(SPEEDS)
    arm = ARMS["C"]
    prior = estimator.seconds(arm, 4.0)
    estimator.record(arm, 100.0, 4.0)
    estimator.record(arm, 100.0, 4.0)
    assert estimator.seconds(arm, 4.0) == pytest.approx((2 * 100 + prior) / 3)
    assert estimator.seconds(arm, 8.0) == pytest.approx((2 * 200 + estimator.formula(arm, 8.0)) / 3)


def test_block_size_formula():
    assert planner.block_size(0, 10, 500) == 1                       # nothing to switch: task by task
    assert planner.block_size(200, 12, 600) == round((2 * 200 * 12 / 600) ** 0.5)
    assert planner.block_size(10_000, 5, 10) == 5                   # capped at the task count


def test_plan_fits_the_budget_and_keeps_every_arm_on_the_same_tasks():
    estimator = planner.Estimator(SPEEDS)
    for minutes in (60, 120, 180):
        plan = planner.make_plan(KEYS, MINUTES, required(), estimator, minutes * 60, 90.0, loaded=TODAY)
        assert plan.estimate_s <= minutes * 60 - planner.RESERVE_S
        more = planner._cost(KEYS[:len(plan.tasks) + 1], MINUTES, required(), estimator, 90.0, TODAY)[0]
        assert len(plan.tasks) == len(KEYS) or more > minutes * 60 - planner.RESERVE_S      # the largest prefix
        assert plan.tasks == KEYS[:len(plan.tasks)]
        per_arm = {name: [t for t, a in plan.runs if a == name] for name in plan.arms}
        assert all(sorted(tasks) == sorted(plan.tasks) for tasks in per_arm.values())


def test_schedule_is_round_robin_by_block_and_snakes_the_weights():
    arms = required()
    runs = planner.schedule(KEYS[:4], arms, 2, loaded=TODAY)
    assert len(runs) == 16
    first_block = runs[:8]
    assert {t for t, _ in first_block} == {"t00", "t01"}            # every arm finishes a block before the next
    assert [a for _, a in first_block][:2] == ["A", "A"]               # starts on the loaded weights
    by_name = {a.name: a for a in arms}
    assert by_name[runs[7][1]].residency == by_name[runs[8][1]].residency     # no reload at the boundary
    assert planner.switches(runs, by_name, TODAY) == 2                # one per block: today -> big, big -> today
    pi_runs = [a for _, a in runs if by_name[a].adapter == "pi"]
    assert pi_runs[:6] == ["B", "B", "C", "C", "D", "D"] and pi_runs[6:] == ["D", "D", "C", "C", "B", "B"]


def test_optional_arms_join_only_with_room():
    estimator = planner.Estimator(SPEEDS)
    arms = required() + [ARMS["E"], ARMS["B2"]]
    tight = planner.make_plan(KEYS, MINUTES, arms, estimator, 90 * 60, 90.0, min_tasks=6)
    assert "E" not in tight.arms and "E" in tight.dropped_arms
    roomy = planner.make_plan(KEYS[:2], {k: 1.0 for k in KEYS}, arms, estimator, 1000 * 60, 90.0, min_tasks=1)
    assert roomy.arms == ["A", "B", "C", "D", "E", "B2"] and roomy.tasks == KEYS[:2]


def test_cap_bounds():
    assert planner.cap_seconds(10) == planner.MIN_CAP_S
    assert planner.cap_seconds(100_000) == planner.MAX_CAP_S
    assert planner.cap_seconds(400) == pytest.approx(1000)


# --------------------------------------------------------------------------- the decision rule

def rows_of(results: dict[str, dict[str, bool]], categories: dict[str, str]) -> list[dict]:
    return [{"task": task, "category": categories[task], "arm": arm, "status": "graded", "passed": ok, "seconds": 10}
            for task, by_arm in results.items() for arm, ok in by_arm.items()]


CATS = {"t1": "bugfix", "t2": "bugfix", "t3": "shell", "t4": "shell"}


def test_combined_on_when_never_behind_and_nothing_lost():
    results = {"t1": {"A": True, "B": False, "C": True, "D": False}, "t2": {"A": False, "B": False, "C": True, "D": True},
               "t3": {"A": False, "B": True, "C": True, "D": True}, "t4": {"A": False, "B": False, "C": False, "D": False}}
    found = decision.decide(rows_of(results, CATS), ["A", "B", "C", "D"], CATS)
    assert found["combined_on"] and found["combined_arm"] == "C" and found["routing"] == {}
    pair = next(p for p in found["pairs"] if p["pair"] == "C vs A")
    assert pair["wins"] == ["t2", "t3"] and pair["losses"] == [] and pair["p_two_sided"] == 0.5


def test_one_lost_task_turns_it_off_unless_tolerated():
    results = {"t1": {"A": True, "B": False, "C": False}, "t2": {"A": False, "B": False, "C": True},
               "t3": {"A": False, "B": False, "C": True}, "t4": {"A": False, "B": True, "C": True}}
    strict = decision.decide(rows_of(results, CATS), ["A", "B", "C"], CATS)
    assert not strict["combined_on"]
    assert strict["verdicts"][0]["tasks_lost"] == ["t1"] and strict["verdicts"][0]["categories_behind"] == []
    assert strict["routing"] == {"bugfix": "A", "shell": "C"}                 # tie in bugfix: 1 each, A first
    assert decision.decide(rows_of(results, CATS), ["A", "B", "C"], CATS, tolerance=1)["combined_on"]


def test_behind_in_a_category_routes_it():
    results = {"t1": {"A": True, "B": True, "C": False}, "t2": {"A": True, "B": False, "C": False},
               "t3": {"A": False, "B": False, "C": True}, "t4": {"A": False, "B": False, "C": True}}
    found = decision.decide(rows_of(results, CATS), ["A", "B", "C"], CATS, tolerance=5)
    assert not found["combined_on"] and found["verdicts"][0]["categories_behind"] == ["bugfix"]
    assert found["routing"] == {"bugfix": "A", "shell": "C"}


def test_d_is_the_combined_arm_when_c_fails():
    results = {"t1": {"A": True, "B": False, "C": False, "D": True}, "t3": {"A": False, "B": True, "C": True, "D": True}}
    found = decision.decide(rows_of(results, CATS), ["A", "B", "C", "D"], CATS)
    assert found["combined_on"] and found["combined_arm"] == "D"


def test_only_complete_tasks_count():
    rows = rows_of({"t1": {"A": True, "C": True}, "t2": {"A": True}}, CATS)
    rows.append({"task": "t2", "category": "bugfix", "arm": "C", "status": "deadline", "passed": False})
    found = decision.decide(rows, ["A", "C"], CATS)
    assert found["complete_tasks"] == ["t1"] and found["incomplete_tasks"] == ["t2"]


def test_strength_needs_six_discordant_tasks():
    assert decision.min_discordant_for(0.05) == 6
    assert "at least 6 discordant" in decision.decide(rows_of({"t1": {"A": True, "C": True}}, CATS), ["A", "C"],
                                                      CATS)["strength"]


# --------------------------------------------------------------------------- guard and integrity

def test_guard_refuses_chats_but_not_its_own_chat():
    answers = {"/api/chat-active/all": {"conversation_ids": ["mine"]}}
    guard = ChatGuard(answers.get, VirtualClock(), poll_s=10)
    assert guard.start_problems() == ["1 chat(s) have a turn in progress"]
    guard.own_ids.add("mine")
    assert guard.start_problems() == [] and not guard.busy()


def test_guard_pause_ends_after_the_limit():
    clock = VirtualClock()
    guard = ChatGuard(lambda path: {"conversation_ids": ["someone"]}, clock, poll_s=30)
    assert guard.wait_idle(120, say=lambda text: None) is None and clock.now() == 120


def test_engine_down_is_not_idle():
    def broken(path):
        raise OSError("refused")
    guard = ChatGuard(broken, VirtualClock())
    assert guard.busy() and len(guard.start_problems()) == 1 and not guard.idle_now()


def test_tool_sets_and_integrity():
    assert arms_mod.tool_set_of({"read_file", "run_shell"}) == arms_mod.CARLEGID_TOOLS
    assert arms_mod.tool_set_of({"read", "bash", "edit", "write"}) == arms_mod.STANDARD_ONLY_TOOLS
    assert arms_mod.tool_set_of({"read", "bash", "git_diff"}) == arms_mod.DUAL_TOOLS
    c, d = ARMS["C"], ARMS["D"]
    assert arms_mod.integrity_problem(c, {c.model}, {"read", "bash", "git_diff"}) == ""
    assert "tool_dialect not applied" in arms_mod.integrity_problem(c, {c.model}, {"read_file", "run_shell"})
    assert "not qwen3.8:27b-pi" in arms_mod.integrity_problem(d, {"qwen3.5:9b"}, {"read"})
    assert arms_mod.integrity_problem(ARMS["A"], {"qwen3.5:9b"}, {"read_file"}) == ""        # auto: any model
    assert c.chat_fields() == {"model": c.model, "tool_dialect": "pi", "tool_dialect_standard_only": False}
    assert ARMS["A"].chat_fields() == {"model": "auto"}


def test_traced_steps_reads_only_step_requests(tmp_path):
    lines = [{"kind": "step", "model": "m1", "tools": [{"type": "function", "function": {"name": "read"}}]},
             {"kind": "side", "model": "judge", "tools": [{"function": {"name": "other"}}]}, {"type": "sample"}]
    (tmp_path / "a.jsonl").write_text("\n".join(json.dumps(x) for x in lines) + "\nnot json\n")
    assert traced_steps(tmp_path) == ({"m1"}, {"read"})


# --------------------------------------------------------------------------- the dry run end to end

def dry(tmp_path, *extra: str) -> dict:
    out = tmp_path / "out"
    assert cli.main(["--dry-run", "--out", str(out), *extra]) == 0
    return json.loads((out / "summary.json").read_text())


def test_dry_run_pipeline_end_to_end(tmp_path):
    summary = dry(tmp_path, "--budget-minutes", "180")
    out = tmp_path / "out"
    for name in ("rows.jsonl", "calibration.json", "plan.json", "summary.json", "summary.md"):
        assert (out / name).is_file(), name
    assert summary["used_s"] <= 180 * 60
    rows = [json.loads(line) for line in (out / "rows.jsonl").read_text().splitlines()]
    graded = [r for r in rows if r["status"] == "graded"]
    assert graded and summary["decision"]["complete_tasks"]
    arms = summary["decision"]["arms"]
    for task in summary["decision"]["complete_tasks"]:
        assert {r["arm"] for r in graded if r["task"] == task} == set(arms)
    text = (out / "summary.md").read_text()
    assert "## Decision rule" in text and "## Statistical strength" in text and "tasks per arm" in text


def test_dry_run_hard_stop_on_a_short_budget(tmp_path):
    summary = dry(tmp_path, "--budget-minutes", "40")
    assert summary["used_s"] <= 40 * 60
    assert summary["ended"]


def test_dry_run_stops_a_run_when_a_chat_starts_and_retries_it(tmp_path):
    # poll 1: the block's guard (idle); poll 2: inside the first run (a chat): stopped, paused, run again
    summary = dry(tmp_path, "--fake-busy-at", "2", "--arms", "A,B,C")
    rows = [json.loads(line) for line in (tmp_path / "out" / "rows.jsonl").read_text().splitlines()]
    assert rows[0]["attempt"] == 2 and rows[0]["status"] == "graded"
    assert summary["decision"]["complete_tasks"]


def test_dry_run_waits_before_a_block_while_a_chat_runs(tmp_path):
    summary = dry(tmp_path, "--fake-busy-at", "1", "--fake-busy-at", "2", "--arms", "A,B,C", "--budget-minutes", "60")
    rows = [json.loads(line) for line in (tmp_path / "out" / "rows.jsonl").read_text().splitlines()]
    assert rows[0]["attempt"] == 1 and summary["used_s"] <= 60 * 60


def test_dry_run_drops_an_arm_whose_traces_disagree(tmp_path):
    summary = dry(tmp_path, "--fake-broken-arm", "C", "--arms", "A,B,C,D")
    assert "C" in summary["dropped_arms"] and "tool_dialect not applied" in summary["dropped_arms"]["C"]
    assert "C" not in summary["decision"]["arms"]


def test_dry_run_calibrate_only_runs_no_task(tmp_path):
    summary = dry(tmp_path, "--calibrate-only")
    assert summary["runs"] == 0 and summary["ended"] == "calibrate-only"
    assert (tmp_path / "out" / "plan.json").is_file()


# --------------------------------------------------------------------------- the live pieces, with fakes

def test_calibration_reads_llama_timings_and_counts_both_switches():
    import harness_ab_calibration as calibration

    calls = []

    def post(body: dict) -> dict:
        calls.append(body["model"])
        return {"usage": {"prompt_tokens": 1500, "completion_tokens": body["max_tokens"]},
                "timings": {"prompt_per_second": 111.0, "predicted_per_second": 4.5}}

    found = calibration.calibrate(post, {TODAY: "small", BIG: "big-pi"}, VirtualClock(), say=lambda text: None)
    assert calls == ["small"] * 3 + ["big-pi"] * 3 + ["small"] * 3             # today -> big -> today
    assert found["speeds"][BIG].prefill_tps == 111.0 and found["speeds"][BIG].decode_tps == 4.5
    assert len(found["measures"]) == 3


def test_calibration_failure_is_reported():
    import harness_ab_calibration as calibration

    def post(body: dict) -> dict:
        raise TimeoutError("no answer")

    with pytest.raises(RuntimeError, match="calibration of small failed"):
        calibration.calibrate(post, {TODAY: "small"}, VirtualClock(), say=lambda text: None)


class FakeAnswer:
    def __init__(self, data):
        self.data = data

    def json(self):
        return self.data


class FakeClient:
    def __init__(self, models: list[str], chat_fields: list[str]):
        self.answers = {"/v1/models": {"data": [{"id": m} for m in models]},
                        "/openapi.json": {"components": {"schemas": {"ChatBody": {"properties": {
                            name: {} for name in ["message", *chat_fields]}}}}}}

    def get(self, url: str, timeout: float = 0):
        return FakeAnswer(self.answers[url.removeprefix("http://e")])


def test_preflight_leaves_out_arms_the_engine_cannot_serve(capsys):
    args = cli.build_parser().parse_args([])
    arms = required()
    client = FakeClient(["qwen3.8:27b-pi"], [])
    keep, problems = cli.preflight(client, "http://e", arms, args)
    assert [a.name for a in keep] == ["A", "B"] and problems == []           # C, D: no per-request dialect
    keep, _ = cli.preflight(FakeClient(["qwen3.8:27b-pi"], list(cli.DIALECT_FIELDS)), "http://e", arms, args)
    assert [a.name for a in keep] == ["A", "B", "C", "D"]
    keep, _ = cli.preflight(FakeClient([], list(cli.DIALECT_FIELDS)), "http://e", arms, args)
    assert [a.name for a in keep] == ["A"]                                   # the 27B aliases are not served


def test_harness_executor_stops_when_a_chat_starts(tmp_path):
    import asyncio
    import time

    from harness_ab_live import abortable_executor

    stopped: list[str] = []
    execute = abortable_executor([], lambda: "a chat started", stopped, poll_s=0.1)
    started = time.monotonic()
    code, _, timed_out = asyncio.run(execute(["sh", "-c", "echo hi; sleep 30"], tmp_path, {}, 60))
    assert code == -9 and not timed_out and stopped == ["a chat started"] and time.monotonic() - started < 10
    stopped.clear()
    execute = abortable_executor([], lambda: "", stopped, poll_s=0.1)
    code, output, timed_out = asyncio.run(execute(["sh", "-c", "echo done"], tmp_path, {}, 60))
    assert (code, output.strip(), timed_out, stopped) == (0, "done", False, [])
    code, _, timed_out = asyncio.run(execute(["sh", "-c", "sleep 30"], tmp_path, {}, 0.3))
    assert code == -9 and timed_out


def test_engine_turn_body_carries_the_arm_and_the_caps():
    from harness_ab_live import EngineRunner

    class Task:
        prompt = "fix it"

    body = EngineRunner(None, "http://e", None, max_steps=33).body(ARMS["D"], Task(), "c1", 600)
    assert body["tool_dialect"] == "pi" and body["tool_dialect_standard_only"] is True
    assert body["model"] == "qwen3.8:27b-pi" and body["max_steps"] == 33 and body["time_budget_s"] == 600
    assert body["autonomous"] and body["freeze_memory"] and body["self_note"] is False


def test_without_adapters_the_standard_arms_run_on_todays_model_with_no_reload():
    """--no-adapters --big-model qwen3.5:9b: B, C, D on today's model itself (the 27B too slow for the machine)."""
    arms = arms_mod.catalogue(today_model="qwen3.5:9b", big="qwen3.5:9b", adapters=False)
    assert {arms[n].model for n in "ABCD"} == {"qwen3.5:9b"}
    assert {arms[n].residency for n in "ABCD"} == {arms_mod.SMALL_RESIDENCY}
    assert arms["C"].chat_fields() == {"model": "qwen3.5:9b", "tool_dialect": "pi", "tool_dialect_standard_only": False}
    assert arms_mod.catalogue()["C"].model == "qwen3.8:27b-pi"          # the default keeps the adapters


def test_a_steps_tools_come_from_the_list_traced_once_under_its_hash(tmp_path):
    """The live trace lists the tools once (the first call, an "analysis" request) and later steps only by
    tools_hash: the steps' names are those of their hash (the live A/B judged every dual arm "carlegid" before)."""
    import json as _json

    rows = [{"kind": "analysis", "model": "m", "tools_hash": "h1",
             "tools": [{"function": {"name": n}} for n in ("read", "read_file", "grep")]},
            {"kind": "step", "model": "m", "tools_hash": "h1"},
            {"kind": "analysis", "model": "m", "tools_hash": "h2", "tools": [{"function": {"name": "web_search"}}]}]
    (tmp_path / "t.jsonl").write_text("\n".join(_json.dumps(r) for r in rows), encoding="utf-8")
    models, names = traced_steps(tmp_path)
    assert models == {"m"} and names == {"read", "read_file", "grep"}
    assert arms_mod.tool_set_of(names) == arms_mod.DUAL_TOOLS
