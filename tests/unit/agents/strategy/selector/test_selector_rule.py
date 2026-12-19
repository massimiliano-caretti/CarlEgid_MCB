"""
LAB-2c, the selector's statistical criterion (engine/agents/lab/decision_rule.py through scoring.beats / pays /
best_arm, ledger_feed, plan.py, scripts/eval/lab_ab.py):

  - the five counterexamples measured with the previous scoring.py are refused / allowed as stated: lean 6/8 at 3 min
    against full 8/8 at 15 min, search none 5/8 at 2 min against best-of-N 8/8 at 20 min, route normal 7/20 at 3 min
    against deep 13/20 at 15 min (each used to win), arena used 7/8 at 15 min against unused 4/8 at 3.75 min (used to
    be blocked), and best_arm(HARNESS) keeps full;
  - allow by evidence: an arm without a keep / no_gain paired A/B is never picked nor explored, whatever its numbers;
    the pseudo-switches of route, delegation, team and arena map to their arms;
  - after a switch, a fall of the chosen arm's pass rate (CUSUM) reverts it, and a lost case at the release gate
    reverts every measured pick, with a line in the plan's ledger;
  - the selector's own A/B: both arms read a read-only snapshot of solution_costs.json and a copy of the ledger, so
    the ON picks differ from OFF exactly when the snapshot says so;
  - off (and lab.strategy_force at its default), no plan: the turn is the one of before.
"""

from __future__ import annotations

import asyncio
import json
import os
import stat
from types import SimpleNamespace

import pytest

from engine.agents.lab.lab_files import LabFiles
from engine.agents.runs import solution_cost
from engine.agents.strategy import strategy_overrides
from engine.agents.strategy.selector import arms as A
from engine.agents.strategy.selector import ledger_feed as L
from engine.agents.strategy.selector import plan as P
from engine.agents.strategy.selector import scoring as S
from tests.support.script_folders import add_script_folders

NEEDED = 8
TEXT = "Fix the bug in calc.py: average() crashes on an empty list"


@pytest.fixture(autouse=True)
def fresh_stores():
    solution_cost.forget_stores()
    L.forget()
    P._snapshots.clear()
    yield
    solution_cost.forget_stores()
    L.forget()
    P._snapshots.clear()


def arm(name, verified, turns, minutes, extra=()):
    """An arm whose failures are spread among its successes, then `extra` outcomes (verified or not) appended."""
    score = S.ArmScore(name)
    outcomes = [(i + 1) * verified // turns > i * verified // turns for i in range(turns)] + list(extra)
    for ok in outcomes:
        score.turns += 1
        score.verified += ok
        score.seconds += minutes * 60
        score.outcomes.append((ok, minutes * 60))
    return score


# --------------------------------------------------------------------------- #
# The counterexamples
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("candidate, baseline", [
    (arm("lean", 6, 8, 3), arm("full", 8, 8, 15)),
    (arm("none", 5, 8, 2), arm("best_of_n", 8, 8, 20)),
    (arm("normal", 7, 20, 3), arm("deep", 13, 20, 15)),
])
def test_a_faster_arm_with_a_lower_success_rate_never_wins(candidate, baseline):
    wins, why, evidence = S.beats(candidate, baseline, NEEDED, proven=True)       # even with its A/B behind it
    assert wins is False and evidence["step"] == "pass_rate" and "quality is never traded for speed" in why


def test_an_arena_that_doubles_the_success_rate_is_not_blocked():
    scores = {A.USED: arm(A.USED, 7, 8, 15), A.UNUSED: arm(A.UNUSED, 4, 8, 3.75)}
    verdict, why, evidence = S.pays(scores, A.USED, A.UNUSED, NEEDED, proven=True)
    assert verdict is True and evidence["step"] == "pass_rate" and why.startswith("runs:")


def test_best_arm_of_the_harness_keeps_full():
    scores = {"full": arm("full", 8, 8, 15), "lean": arm("lean", 6, 8, 3)}
    pick = S.best_arm(A.HARNESS, scores, "full", A.COMPARED[A.HARNESS], set(), NEEDED, proven={"lean"})
    assert pick.arm == "full" and not pick.changed


def test_the_rule_lets_an_equally_good_faster_arm_through_at_a_look_only():
    fast, slow = arm("lean", 64, 64, 3), arm("full", 64, 64, 15)
    wins, why, evidence = S.beats(fast, slow, NEEDED, proven=True)
    assert wins and evidence["look"] == 64 and evidence["ni_upper"] < 0.05 and "non-inferior" in why
    # 70 turns each: still decided on the first 64 (the next look is 128): no test between looks
    assert S.beats(arm("lean", 70, 70, 3), arm("full", 70, 70, 15), NEEDED, proven=True)[2]["look"] == 64
    # one failure more on 32 turns: non-inferiority not shown at n = 32
    wins, _, evidence = S.beats(arm("lean", 31, 32, 3), arm("full", 32, 32, 15), NEEDED, proven=True)
    assert wins is False and evidence["step"] == "pass_rate"
    wins, _, evidence = S.beats(arm("lean", 32, 32, 3), arm("full", 32, 32, 15), NEEDED, proven=True)
    assert wins is False and evidence["step"] == "non_inferiority" and evidence["ni_upper"] >= 0.05


# --------------------------------------------------------------------------- #
# Allow by evidence
# --------------------------------------------------------------------------- #

def test_an_arm_without_a_kept_paired_ab_is_never_picked():
    scores = {"full": arm("full", 64, 64, 15), "lean": arm("lean", 64, 64, 1)}
    for proven in (set(), {"full"}):
        pick = S.best_arm(A.HARNESS, scores, "full", A.COMPARED[A.HARNESS], set(), NEEDED, proven=proven)
        assert pick.arm == "full" and "no paired lab A/B kept harness lean" in pick.reason
    picked = S.best_arm(A.HARNESS, scores, "full", A.COMPARED[A.HARNESS], set(), NEEDED, proven={"lean"})
    assert picked.arm == "lean"


def test_the_ledger_proves_by_keep_or_no_gain_and_maps_the_pseudo_switches():
    verdicts = [{"id": "a", "switch": "lab.strategy_force.route", "on": "deep", "decision": "keep"},
                {"id": "b", "switch": "lab.strategy_force.arena", "on": "unused", "decision": "no_gain"},
                {"id": "c", "switch": "lab.strategy_force.delegation", "on": "unused", "decision": "inconclusive"},
                {"id": "d", "switch": "lab.strategy_force.team", "on": "unused", "decision": "reject"},
                {"id": "e", "switch": "agent.best_of_n", "on": "off", "decision": "keep"},
                {"id": "f", "switch": "agent.plan_gate", "on": False, "decision": "no_gain"},
                {"id": "g", "switch": "agent.harness", "on": "auto", "decision": "keep"},         # not an arm
                {"id": "h", "switch": "lab.strategy_force.route", "on": "deep", "decision": "reject"}]   # older
    view = L.view_of(verdicts, None)
    assert view.proven_in(A.ROUTE) == {A.DEEP} and view.proven_in(A.ARENA) == {A.UNUSED}
    assert view.proven_in(A.DELEGATION) == set() and view.barred_in(A.TEAM) == {A.UNUSED}
    assert view.proven_in(A.SEARCH) == {A.NONE} and view.proven_in(A.PLAN) == {A.DIRECT}
    assert view.proven_in(A.HARNESS) == set() and view.barred_in(A.ROUTE) == set()       # the newest decides


# --------------------------------------------------------------------------- #
# Step 4: the revert
# --------------------------------------------------------------------------- #

def test_a_fall_of_the_chosen_arms_pass_rate_reverts_it():
    baseline = arm("full", 64, 64, 15)
    steady = arm("lean", 64, 64, 3, extra=[True] * 40)
    assert S.best_arm(A.HARNESS, {"full": baseline, "lean": steady}, "full", A.COMPARED[A.HARNESS], set(), NEEDED,
                      proven={"lean"}).arm == "lean"
    falling = arm("lean", 64, 64, 3, extra=[True, False] * 20)        # 50% after the look that switched it
    pick = S.best_arm(A.HARNESS, {"full": baseline, "lean": falling}, "full", A.COMPARED[A.HARNESS], set(), NEEDED,
                      proven={"lean"})
    assert pick.arm == "full" and "reverted" in pick.evidence and "CUSUM" in pick.reason
    agents = {A.USED: arm(A.USED, 64, 64, 15), A.UNUSED: arm(A.UNUSED, 64, 64, 3, extra=[False] * 12)}
    verdict, why, evidence = S.pays(agents, A.USED, A.UNUSED, NEEDED, proven=True)
    assert verdict is True and "reverted" in evidence and "CUSUM" in why


def make(tmp_path, *, on=True, force=None):
    settings = SimpleNamespace(
        agent=SimpleNamespace(harness="full", strategy_overrides={}, best_of_n="auto", tree_search="off"),
        lab=SimpleNamespace(strategy_selector=on, strategy_explore_share=0.0,
                            strategy_force=force or {"route": "", "delegation": "", "team": "", "arena": ""}),
        paths=SimpleNamespace(data_dir=str(tmp_path)))
    services = SimpleNamespace(settings=settings, memory_planner=None)
    recorder = SimpleNamespace(events=[], parts={}, run_id="run-1")
    recorder.decision = lambda kind, text="", **data: recorder.events.append({"type": kind, "text": text, **data})
    recorder.set_part = recorder.parts.__setitem__
    turn = SimpleNamespace(
        coding_task=True, recorder=recorder, plan_turn=False, fast=False, user_text=TEXT, deep=False,
        model=SimpleNamespace(name="m", prompt_family=""), complex_task=False, classification=None,
        effort_decision=SimpleNamespace(effort="normal", score=0, reason="bug_fix"),
        tool_context=SimpleNamespace(effort="normal", verification_level="standard"),
        delegation_turn=SimpleNamespace(effort="normal"))
    from engine.agents.chat.request import ChatTurnRequest

    return services, turn, ChatTurnRequest(conversation_id="c", message=TEXT, effort="normal")


def planned(services, turn, request):
    plan = asyncio.run(P.plan_turn(services, turn, request, {}))
    if plan is not None:
        P.end_turn(plan)
    return plan


def route_entries(machine, normal=(4, 12, 900), deep=(15, 1, 300)):
    found = []
    for name, (verified, failed, seconds) in ((A.NORMAL, normal), (A.DEEP, deep)):
        total = verified + failed
        found += [{"model": "m", "machine": machine, "kind": strategy_overrides.task_kind(TEXT), "seconds": seconds,
                   "outcome": "accepted" if (i + 1) * verified // total > i * verified // total else "failed",
                   "arms": {A.ROUTE: name}} for i in range(total)]
    return found


def machine_of(services):
    from engine.agents.strategy.strategy_budget import current_machine

    return asyncio.run(current_machine(services))


def keep_route(data_dir):
    LabFiles(data_dir, None).write_verdict({"format": 1, "id": "keep-deep", "switch": "lab.strategy_force.route",
                                            "on": "deep", "decision": "keep"})
    L.forget()


def test_a_lost_case_at_the_release_gate_reverts_the_measured_picks_with_a_ledger_line(tmp_path):
    services, turn, request = make(tmp_path)
    store = solution_cost.store_for(services)
    for entry in route_entries(machine_of(services)):
        store.record(entry)
    keep_route(tmp_path)
    assert planned(services, turn, request).picks[A.ROUTE].arm == A.DEEP
    LabFiles(tmp_path, None).add_gate({"id": "g1", "ok": False, "lost": [{"case_id": "x"}]})
    L.forget()
    services, turn, request = make(tmp_path)
    plan = planned(services, turn, request)
    assert plan.picks[A.ROUTE].arm == A.NORMAL and request.effort == "normal"
    assert "measured picks reverted: the last release gate lost 1 conquered case" in plan.ledger


# --------------------------------------------------------------------------- #
# Forced arms and the switch off
# --------------------------------------------------------------------------- #

def test_off_with_nothing_forced_makes_no_plan_and_a_forced_arm_needs_no_selector(tmp_path):
    services, turn, request = make(tmp_path, on=False)
    assert planned(services, turn, request) is None and not turn.recorder.events
    assert P.forced_arms(services.settings) == {}
    assert P.forced_arms(SimpleNamespace(lab=SimpleNamespace(strategy_force={"route": "fast", "team": "used"}))) == {}
    services, turn, request = make(tmp_path, on=False, force={"route": "deep", "team": "unused"})
    plan = planned(services, turn, request)
    assert plan.forced == {"route": "deep", "team": "unused"} and request.effort == "deep"
    assert plan.agents[A.TEAM].blocked and not plan.picks[A.ROUTE].explored


# --------------------------------------------------------------------------- #
# The selector's own A/B (scripts/eval/lab_ab.py)
# --------------------------------------------------------------------------- #

def lab_ab():
    import importlib

    add_script_folders("eval")
    return importlib.import_module("lab_ab")


def test_the_arms_read_a_read_only_snapshot_and_the_ledger_and_on_picks_follow_it(tmp_path, monkeypatch):
    script = lab_ab()
    source, isolated = tmp_path / "live", tmp_path / "isolated"
    source.mkdir()
    services, _, _ = make(isolated)
    machine = machine_of(services)

    def arm_picks(entries):
        (source / solution_cost.STATS_FILE).write_text(json.dumps({"version": 1, "entries": entries}))
        keep_route(source)
        results = {}
        for on in (False, True):
            solution_cost.forget_stores()
            P._snapshots.clear()
            with script.snapshot_of(source) as snapshot:
                assert stat.S_IMODE(snapshot.stat().st_mode) == 0o444 and os.environ[P.SNAPSHOT_ENV] == str(snapshot)
                script.copy_ledger(source, isolated, None)
                L.forget()
                services, turn, request = make(isolated, on=on)
                plan = planned(services, turn, request)
                results[on] = plan.picks[A.ROUTE].arm if plan else None
            assert P.SNAPSHOT_ENV not in os.environ and not snapshot.exists()
        return results

    assert arm_picks(route_entries(machine)) == {False: None, True: A.DEEP}           # the snapshot says deep
    assert arm_picks(route_entries(machine, deep=(4, 12, 900))) == {False: None, True: A.NORMAL}   # it says nothing
    assert not (isolated / solution_cost.STATS_FILE).exists()                         # nothing of the snapshot copied
    assert LabFiles(isolated, None).verdicts()[0]["id"] == "keep-deep"
    with script.snapshot_of(tmp_path / "empty") as nothing:                           # no file: no snapshot
        assert nothing is None and P.SNAPSHOT_ENV not in os.environ
