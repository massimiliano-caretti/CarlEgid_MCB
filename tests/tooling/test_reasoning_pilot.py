"""
RSN-M2, the method-ranker pilot, offline (no model, no GPU, no engine started): the pre-registered plan and its exact
worst case, the dry run that starts nothing, the interleaved order, the four arms at the single hint slot (on the
method-ranker report's batching fixture, through the real turn entry point), a session that keeps every run, goes on
from the kept ones, warms up first and stops at its limit, the per-run cap of the lab's task runner, the analysis and
its stop rules, the RSN-DATA rows through the existing builder, and the trials runner's waiting entry.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.agents.intent import IntentContract
from engine.agents.reasoning import slot
from engine.agents.reasoning import turn as reasoning_turn
from engine.agents.reasoning.exposure import Exposure
from engine.maintenance.evaluation import plans
from tests.support.script_folders import add_script_folders
from tests.unit.agents.reasoning.test_batching_fixture import SERVICE, service

add_script_folders("eval", "trials", "bench", "ci")
import lab_tasks  # noqa: E402
import plan_waiting  # noqa: E402
import reasoning_pilot as pilot  # noqa: E402
import reasoning_pilot_arms as arms  # noqa: E402
import reasoning_pilot_plan as pp  # noqa: E402
import reasoning_pilot_report as report  # noqa: E402
import trial_plan  # noqa: E402

PLAN = pp.load_plan()
CASES = pp.problems()
BOTH = ["batchable", "repeated_inputs", "immutable_inputs"]          # bin_packing and reuse_by_key both admissible


# --------------------------------------------------------------------------- the plan, its worst case, the dry run

def test_the_plan_is_valid_and_frozen_before_any_run():
    assert plans.problems(PLAN, "rsn-m2-pilot") == []
    assert PLAN["conditions"] == list(pp.ARMS) and PLAN["baseline"] == "N" and PLAN["sample"]["n"] == 144
    frozen = PLAN["frozen"]
    assert frozen["budget_s"] == 240 and frozen["run_limit_s"] == 330 and frozen["seeds"] == [42, 43, 44]
    assert pp.WARM_UP_SEED not in frozen["seeds"]


def test_the_worst_case_is_exact():
    worst = pp.worst_case(PLAN, 144)
    assert worst["one_session_s"] == 145 * 330 and pp.clock(worst["one_session_s"]) == "13 h 17 min 30 s"
    assert (worst["sessions"], worst["runs_per_session"]) == (3, 50)
    assert worst["in_sessions_s"] == 147 * 330 and pp.clock(worst["in_sessions_s"]) == "13 h 28 min 30 s"
    assert worst["per_seed_block_s"] == 49 * 330 <= 5 * 3600                  # one seed block fits a 5-hour night
    assert (worst["runs_per_session"] + 1) * 330 <= PLAN["frozen"]["session_h"] * 3600
    entry = next(t for t in plan_waiting.WAITING if t.id == "rsn-m2-pilot")
    assert PLAN["frozen"]["session_h"] * 60 < entry.cap_min <= 300           # the session ends before the trial cap


def test_the_dry_run_prints_the_plan_and_starts_nothing(capsys, monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("the dry run started something")

    monkeypatch.setattr(pilot.subprocess, "run", refuse)
    monkeypatch.setattr(pilot, "run_child", refuse)
    assert pilot.main(["--dry-run"]) == 0
    printed = capsys.readouterr().out
    assert "WORST CASE: 13 h 17 min 30 s in one session" in printed and "13 h 28 min 30 s in all" in printed
    assert "cap 240 s per run for every arm" in printed and "Nothing ran" in printed
    assert printed.count("task-rsn-") >= 12 and PLAN["frozen"]["digests"]["model"] in printed


def test_the_order_is_interleaved_and_complete():
    runs = pp.order(CASES, [42, 43, 44])
    assert len(runs) == 144 and len({(r["case"], r["seed"], r["arm"]) for r in runs}) == 144
    assert [r["seed"] for r in runs] == sorted(r["seed"] for r in runs)            # seed blocks in order
    families = {c["id"]: c["family"] for c in CASES}
    first_block = list(dict.fromkeys(r["case"] for r in runs if r["block"] == 0))
    assert [families[c] for c in first_block[:4]] == list(pp.FAMILIES)
    for block in range(3):
        groups = [runs[i:i + 4] for i in range(block * 48, block * 48 + 48, 4)]
        assert all(len({r["case"] for r in group}) == 1 for group in groups)
        for position in range(4):
            assert sorted(group[position]["arm"] for group in groups) == sorted(pp.ARMS * 3)


# --------------------------------------------------------------------------- the arms at the slot

def _slot(properties: list[str]) -> tuple[IntentContract, Exposure, object]:
    from engine.agents.reasoning.methods import matcher

    contract = IntentContract(goal="speed up the service")
    exposure = Exposure(hard=True, structure_requested=True, structure_status="valid")
    structure = service(properties)
    matcher.apply(contract, structure, exposure)
    return contract, exposure, structure


def test_d_keeps_n_withdraws_a_takes_the_next_admissible_g_a_cue_of_the_same_length():
    contract, exposure, structure = _slot(BOTH)
    d_key, d_hint = exposure.chosen, contract.hint
    assert len(arms.ordered(structure)) == 2
    assert arms.shape("D", contract, exposure, structure) == {"pilot_arm": "D", "default": d_key, "choice": d_key,
                                                              "collapsed": "", "fallback": "", "target_chars": 0}
    contract, exposure, structure = _slot(BOTH)
    assert arms.shape("N", contract, exposure, structure)["choice"] == "silence"
    assert contract.hint == "" and exposure.suppressed["method"] == d_key and not exposure.hint_sent
    contract, exposure, structure = _slot(BOTH)
    record = arms.shape("A", contract, exposure, structure)
    other = ({"bin_packing@1", "reuse_by_key@1"} - {d_key}).pop()
    assert record["choice"] == other == exposure.chosen and contract.hint != d_hint and exposure.ranker == record
    contract, exposure, structure = _slot(BOTH)
    record = arms.shape("G", contract, exposure, structure)
    cue = contract.hint.removeprefix(slot.PREFIX)
    assert record["choice"] == arms.GENERIC_ID and record["target_chars"] == len(d_hint) - len(slot.PREFIX)
    assert 0 <= record["target_chars"] - len(cue) <= 15 and cue in (arms.GENERIC_TEXT + " " + arms.GENERIC_TEXT)
    assert not any(word in cue.lower() for word in ("batch", "bin", "reuse", "key", "solver"))


def test_identical_arms_are_recorded_as_collapsed():
    contract, exposure, structure = _slot(["batchable"])                    # one admissible card: A = D
    assert arms.shape("A", contract, exposure, structure)["collapsed"] == "D"
    contract, exposure, structure = _slot([])                               # D silent: N = D, G at the median
    assert arms.shape("N", contract, exposure, structure)["collapsed"] == "D"
    contract, exposure, structure = _slot([])
    record = arms.shape("G", contract, exposure, structure)
    assert record["target_chars"] == arms.reference_chars() and contract.hint.startswith(slot.PREFIX)
    with pytest.raises(ValueError):
        arms.shape("X", contract, exposure, structure)


def test_the_arm_reaches_the_slot_through_the_real_turn_entry_point(monkeypatch):
    monkeypatch.setattr(reasoning_turn, "_rank", reasoning_turn._rank)       # restored after the test
    arms.install("A")
    events = []
    settings = SimpleNamespace(reasoning=SimpleNamespace(problem_structure=True, method_hints=True))
    loop = SimpleNamespace(intent=IntentContract(goal="speed up the service"), _services=SimpleNamespace(
        settings=settings), _trace=SimpleNamespace(event=lambda kind, text, **data: events.append(data)))
    exposure = asyncio.run(reasoning_turn.after_contract_async(
        loop, {"structure": json.dumps({**SERVICE, "properties": BOTH})}))
    assert exposure.ranker["pilot_arm"] == "A" and exposure.ranker["choice"] != exposure.ranker["default"]
    assert json.loads(events[0]["record"])["ranker"]["pilot_arm"] == "A"     # the trace carries it to the record


# --------------------------------------------------------------------------- a session and the cap

def _child_result(passed: bool) -> dict:
    exposure = {"hint_sent": True, "chosen": "bin_packing@1", "hint_tokens": 40, "hint_source": "method",
                "ranker": {"pilot_arm": "D", "default": "bin_packing@1", "choice": "bin_packing@1"}}
    record = {"format": 1, "source": "lab", "case_id": "x", "set": "development", "seed": 42, "arm": "",
              "model": "qwen3.5:9b", "live": True, "verified": passed, "seconds": 30.0, "tokens": 900,
              "exposure": exposure}
    return {"passed": passed, "seconds": 30.0, "capped": False, "error": "", "record": record}


def test_a_session_keeps_each_run_goes_on_and_stops_at_its_limit(tmp_path):
    runs = pp.order(CASES, [42])[:6]
    context = {"plan": pp.plan_digest(PLAN), "model": "qwen3.5:9b", "model_digest": "d", "commit": "c"}
    commands, clock = [], iter(range(0, 10_000, 100))
    child = lambda command, limit: commands.append(command) or _child_result(True)       # noqa: E731
    found = pilot.session(PLAN, CASES, runs, tmp_path, context, session_s=330 + 250, busy=lambda: "",
                          child=child, now=lambda: next(clock), log=lambda _: None)
    assert found == {"ran": 2, "left": 4}
    assert commands[0][commands[0].index("--seed") + 1] == str(pp.WARM_UP_SEED)          # the warm-up first
    assert "--live" in commands[1] and commands[1][commands[1].index("--cap") + 1] == "240"
    kept = pilot.kept(tmp_path, context["plan"], "qwen3.5:9b")
    assert len(kept) == 2 and len(list((tmp_path / "runs").glob("*.json"))) == 2
    first = kept[(runs[0]["case"], 42, runs[0]["arm"])]
    assert first["record"]["source"] == "pilot" and first["record"]["arm"] == runs[0]["arm"]
    assert first["record"]["family"] and first["record"]["repository"] == runs[0]["case"]
    commands.clear()
    found = pilot.session(PLAN, CASES, runs, tmp_path, context, session_s=10 ** 6, busy=lambda: "", child=child,
                          now=lambda: 0, log=lambda _: None)
    assert found == {"ran": 4, "left": 0} and len(commands) == 5                         # warm-up + the 4 left
    with pytest.raises(SystemExit):
        pilot.kept(tmp_path, "another-plan", "qwen3.5:9b")


def test_the_live_run_refuses_another_model_digest(monkeypatch):
    import bench_identity

    monkeypatch.setattr(bench_identity, "model_digests", lambda base, names: {"qwen3.5:9b": "0123456789abcdef"})
    with pytest.raises(SystemExit, match="a new plan, never an edit"):
        pilot.frozen_facts(PLAN)
    frozen = PLAN["frozen"]["digests"]["model"]
    monkeypatch.setattr(bench_identity, "model_digests", lambda base, names: {"qwen3.5:9b": frozen + "ffff"})
    facts = pilot.frozen_facts(PLAN)
    assert facts["model_digest"] == frozen and facts["plan"] == pp.plan_digest(PLAN) and len(facts["settings"]) == 12


def test_a_killed_or_crashed_run_is_a_failed_run(monkeypatch):
    def timeout(*args, **kwargs):
        raise pilot.subprocess.TimeoutExpired("x", 1)

    monkeypatch.setattr(pilot.subprocess, "run", timeout)
    assert pilot.run_child(["x"], 330) | {"seconds": 0} == {"passed": False, "killed": True, "seconds": 0,
                                                              "error": "killed at the run's hard limit (330 s)"}
    monkeypatch.setattr(pilot.subprocess, "run", lambda *a, **k: SimpleNamespace(returncode=1, stdout="", stderr="no"))
    assert pilot.run_child(["x"], 330)["passed"] is False


def test_the_task_runner_stops_the_turn_at_the_cap_and_grades_the_work_as_it_was(tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    (work / "a.py").write_text("before\n")
    stopped = []

    async def turn():
        (work / "a.py").write_text("within the cap\n")
        await asyncio.sleep(30)

    async def stop_and_wait(conversation_id, timeout_s):
        (work / "late.py").write_text("after the cap\n")                 # a write after the cap: put back
        stopped.append((conversation_id, timeout_s))

    runner = SimpleNamespace(stop_and_wait=stop_and_wait)
    record, capped = asyncio.run(lab_tasks.capped(None, runner, {"conversation_id": "c1", "errors": []}, turn(),
                                                  0.2, work))
    assert capped and stopped == [("c1", lab_tasks.STOP_GRACE_S)]
    assert (work / "a.py").read_text() == "within the cap\n" and not (work / "late.py").exists()
    assert "stopped at the 0.2 s cap (1 file(s) written after it put back)" in record["errors"][0]

    async def quick():
        return {"conversation_id": "c2", "errors": []}

    assert asyncio.run(lab_tasks.capped(None, runner, {}, quick(), None, work)) == ({"conversation_id": "c2",
                                                                                     "errors": []}, False)


# --------------------------------------------------------------------------- the analysis and the stop rules

def _runs(outcome) -> list[dict]:
    """Every planned run; outcome(case, seed, arm) -> passed."""
    found = []
    for run in pp.order(CASES, [42, 43, 44]):
        family = next(c["family"] for c in CASES if c["id"] == run["case"])
        found.append({**run, "family": family, "passed": outcome(run["case"], run["seed"], run["arm"]),
                      "seconds": 60.0, "tokens": 1000, "hint": {"tokens": 40 if run["arm"] != "N" else 0},
                      "pilot": {"pilot_arm": run["arm"], "default": "bin_packing@1", "collapsed": ""}})
    return found


@pytest.fixture(autouse=True)
def _fewer_resamples(monkeypatch):
    monkeypatch.setattr(report, "BOOTSTRAP_SAMPLES", 400)


def test_silence_always_best_is_a_fixed_action_and_stops():
    found = report.analyse(_runs(lambda case, seed, arm: arm == "N"), CASES, PLAN)
    assert found["vs_silence"]["D"]["losses"] == 36 and found["vs_silence"]["D"]["net"] == -1.0
    assert found["recoverable"]["search"]["recoverable"] == 9 and found["recoverable"]["search"]["units"] == 9
    assert found["decision"] == "stop_fixed_action" and "always N" in found["why"]


def test_a_generic_cue_that_matches_the_hint_stops_the_line_of_work():
    found = report.analyse(_runs(lambda case, seed, arm: arm in ("D", "G")), CASES, PLAN)
    assert found["vs_silence"]["D"]["net"] == found["vs_silence"]["G"]["net"] == 1.0
    assert found["vs_silence"]["D"]["net_lo"] is not None and found["decision"] == "stop_generic_cue"


def test_repeatable_choices_in_two_families_continue_to_the_ranker():
    batching = {c["id"] for c in CASES if c["family"] == "batching"}
    search = {c["id"] for c in CASES if c["family"] == "search"}
    first_two = sorted(batching)[:1] + sorted(search)[:1]

    def outcome(case, seed, arm):              # D wins most units, A rescues two problems on two seeds, N one problem
        if case in first_two and seed in (42, 43):
            return arm == ("A" if case in batching else "N")
        return arm == "D"
    found = report.analyse(_runs(outcome), CASES, PLAN)
    assert found["recoverable"]["batching"]["repeatable"] == sorted(batching)[:1]
    assert found["oracle"] - found["best_fixed"] == 4 and found["decision"] == "continue_rsn_m3"
    assert "DECISION: continue_rsn_m3" in report.text(found)


def test_an_incomplete_pilot_decides_nothing():
    found = report.analyse(_runs(lambda case, seed, arm: True)[:50], CASES, PLAN)
    assert found["decision"] == "incomplete" and found["graded"] == 50


def test_the_learning_rows_are_d_n_and_a_through_the_existing_builder():
    runs = []
    for arm, verified in (("D", False), ("A", True), ("N", False), ("G", True)):
        child = _child_result(verified)
        child["record"]["exposure"] = {**child["record"]["exposure"], "hint_sent": arm != "N",
                                       "chosen": "" if arm == "N" else "bin_packing@1"}
        run = {"case": "task-rsn-batch_price_lines", "seed": 42, "arm": arm}
        case = next(c for c in CASES if c["id"] == run["case"])
        runs.append(pilot.summary(child, run, case, {"plan": "p", "model": "m"}))
    rows, manifest = report.learning_rows(runs)
    assert sorted(r["arm"] for r in rows) == ["A", "D", "N"] and manifest["rows"] == 3
    assert {r["arm"]: r["effect"] for r in rows} == {"A": 1, "D": 0, "N": None}
    assert all(r["family"] == "batching" and r["source"] == "pilot" for r in rows)


# --------------------------------------------------------------------------- the trials runner's entry

def test_the_waiting_entry_runs_a_session_in_a_folder_kept_across_dates():
    entry = next(t for t in plan_waiting.WAITING if t.id == "rsn-m2-pilot")
    assert entry.lane == trial_plan.GPU and entry.pause == "self" and entry.resumable and not entry.switches
    ctx = trial_plan.Ctx(out=Path("/tmp/run/2026-12-23"), work=Path("/tmp/work"))
    command = entry.command(ctx)
    assert command[command.index("--out") + 1] == "/tmp/run/rsn-m2-pilot" and "--live" in command
    assert float(command[command.index("--max-hours") + 1]) == PLAN["frozen"]["session_h"]
    assert command[command.index("--checkpoint") + 1] == str(ctx.out / "rsn-m2-pilot.checkpoint.json")
