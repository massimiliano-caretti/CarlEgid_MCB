"""
The strategy selector's decisions (LAB-2, engine/agents/strategy/selector/), pure parts:

  - the score: verified solutions per hour per arm from the solution-cost entries (LAB-1's metric), the exact tests;
  - an arm replaces the old behaviour only by the lab's rule (LAB-2c: a paired A/B kept it, its pass rate no lower and
    non-inferior, then a higher rate per hour at a fixed look); test_selector_rule.py has the counterexamples;
  - an extra agent is refused only when working without it wins by the same rule, and runs as before unmeasured;
  - LAB-1's ledger: a kept A/B proves its arm, a rejected one bars it, a lost case at the release gate stops the
    exploration and reverts the measured picks;
  - the arms of a finished turn, and the entries the selector reads (model x machine x kind).
"""

from __future__ import annotations

import json
from types import SimpleNamespace

from engine.agents.strategy.selector import arms as A
from engine.agents.strategy.selector import ledger_feed as L
from engine.agents.strategy.selector import scoring as S

NEEDED = 8


def entries(dimension, arm, verified, failed, seconds_each):
    """The turns of one arm, its failures spread evenly among its successes (as a real arm's, in time order)."""
    total = verified + failed
    return [{"outcome": "accepted" if (i + 1) * verified // total > i * verified // total else "failed",
             "seconds": seconds_each, "arms": {dimension: arm}} for i in range(total)]


# --------------------------------------------------------------------------- #
# Score and tests
# --------------------------------------------------------------------------- #

def test_buckets_count_costed_turns_of_the_compared_arms_only():
    found = S.buckets(entries(A.ROUTE, A.NORMAL, 2, 2, 900)
                      + [{"outcome": "no_change", "seconds": 50, "arms": {A.ROUTE: A.NORMAL}},
                         {"outcome": "interrupted", "seconds": 50, "arms": {A.ROUTE: A.NORMAL}},
                         {"outcome": "accepted", "seconds": 50, "arms": {A.ROUTE: "explicit"}}])
    normal = found[A.ROUTE][A.NORMAL]
    assert (normal.turns, normal.verified, normal.seconds) == (4, 2, 3600)
    assert normal.per_hour == 2.0 and normal.rate == 0.5           # LAB-1: verified / (seconds / 3600)
    assert "explicit" not in found[A.ROUTE] and set(found) == set(A.COMPARED)


def test_poisson_test_is_exact_and_safe():
    assert abs(S.poisson_one_sided(10, 1.0, 2, 1.0) - 79 / 4096) < 1e-12     # binomial(12, 1/2): P(X >= 10)
    assert S.poisson_one_sided(0, 1.0, 0, 1.0) == 1.0
    assert S.poisson_one_sided(3, 0.0, 1, 1.0) == 1.0
    assert 0.0 <= S.poisson_one_sided(900, 10.0, 700, 10.0) <= 1.0           # large counts: no overflow


def test_an_arm_wins_only_on_evidence():
    fast = S.buckets(entries(A.ROUTE, A.DEEP, 64, 0, 300))[A.ROUTE][A.DEEP]          # 12 per hour, 64/64
    slow = S.buckets(entries(A.ROUTE, A.NORMAL, 64, 0, 900))[A.ROUTE][A.NORMAL]      # 4 per hour, 64/64
    wins, why, evidence = S.beats(fast, slow, NEEDED, proven=True)
    assert wins and "verified solutions per hour" in why and evidence["p_per_hour"] < evidence["alpha_test"]
    assert evidence["look"] == 64 and evidence["ni_upper"] < 0.05 and evidence["step"] == "ok"
    unproven = S.beats(fast, slow, NEEDED)                                            # no paired A/B: never
    assert unproven[0] is False and "no paired lab A/B" in unproven[1] and unproven[2]["step"] == "evidence"
    few = S.ArmScore("deep", 7, 7, 700)
    assert S.beats(few, slow, NEEDED, proven=True)[0] is False
    assert "not enough samples" in S.beats(few, slow, NEEDED, proven=True)[1]
    close = S.buckets(entries(A.ROUTE, A.DEEP, 64, 0, 850))[A.ROUTE][A.DEEP]
    assert S.beats(close, slow, NEEDED, proven=True)[0] is False                      # inside the noise: baseline kept


def test_quality_is_never_traded_for_speed():
    # many more verified per hour because each turn is very short, but a far lower pass rate
    cheap = S.ArmScore("lean", 40, 8, 40 * 30)
    careful = S.ArmScore("full", 10, 10, 10 * 600)
    wins, why, evidence = S.beats(cheap, careful, NEEDED, proven=True)
    assert wins is False and "quality is never traded for speed" in why and evidence["step"] == "pass_rate"


def test_best_arm_keeps_the_baseline_without_a_winner_and_skips_barred_arms():
    scores = S.buckets(entries(A.SEARCH, A.NONE, 64, 0, 900) + entries(A.SEARCH, A.BEST_OF_N, 64, 0, 400)
                       + entries(A.SEARCH, A.TREE_SEARCH, 64, 0, 300))
    every = {A.BEST_OF_N, A.TREE_SEARCH}
    pick = S.best_arm(A.SEARCH, scores[A.SEARCH], A.NONE, A.COMPARED[A.SEARCH], set(), NEEDED, proven=every)
    assert pick.changed and pick.arm == A.TREE_SEARCH                     # the best of the winners
    barred = S.best_arm(A.SEARCH, scores[A.SEARCH], A.NONE, A.COMPARED[A.SEARCH], {A.TREE_SEARCH}, NEEDED,
                        proven=every)
    assert barred.arm == A.BEST_OF_N
    unproven = S.best_arm(A.SEARCH, scores[A.SEARCH], A.NONE, A.COMPARED[A.SEARCH], set(), NEEDED,
                          proven={A.BEST_OF_N})
    assert unproven.arm == A.BEST_OF_N                                    # tree search faster, never tested: not chosen
    only = S.best_arm(A.SEARCH, scores[A.SEARCH], A.NONE, [A.NONE], set(), NEEDED, proven=every)
    assert not only.changed and only.arm == A.NONE
    empty = S.best_arm(A.SEARCH, {}, A.BEST_OF_N, A.COMPARED[A.SEARCH], set(), NEEDED, proven=every)
    assert not empty.changed and "not enough samples" in empty.reason
    reverted = S.best_arm(A.SEARCH, scores[A.SEARCH], A.NONE, A.COMPARED[A.SEARCH], set(), NEEDED, proven=every,
                          revert="the last release gate lost 1 conquered case")
    assert not reverted.changed and reverted.evidence["reverted"] and "measured picks reverted" in reverted.reason


def test_an_extra_agent_pays_its_cost_or_does_not_run():
    paying = S.buckets(entries(A.DELEGATION, A.USED, 8, 0, 600) + entries(A.DELEGATION, A.UNUSED, 4, 4, 600))
    assert S.pays(paying[A.DELEGATION], A.USED, A.UNUSED, NEEDED, proven=True)[0] is True
    losing = S.buckets(entries(A.DELEGATION, A.USED, 64, 0, 1800) + entries(A.DELEGATION, A.UNUSED, 64, 0, 600))
    verdict, why, evidence = S.pays(losing[A.DELEGATION], A.USED, A.UNUSED, NEEDED, proven=True)
    assert verdict is False and "does not pay its cost" in why and evidence["used"]["turns"] == 64
    assert S.pays(losing[A.DELEGATION], A.USED, A.UNUSED, NEEDED)[0] is True        # refusing it needs its A/B
    unmeasured = S.buckets(entries(A.DELEGATION, A.USED, 2, 6, 1800))
    assert S.pays(unmeasured[A.DELEGATION], A.USED, A.UNUSED, NEEDED)[0] is None       # runs as before


# --------------------------------------------------------------------------- #
# LAB-1's ledger
# --------------------------------------------------------------------------- #

def test_a_rejected_ab_bars_its_arm_and_the_newest_verdict_decides():
    verdicts = [{"id": "v3", "switch": "agent.harness", "on": "lean", "decision": "reject"},
                {"id": "v2", "switch": "agent.best_of_n", "on": "on", "decision": "keep"},
                {"id": "v1", "switch": "agent.best_of_n", "on": "on", "decision": "reject"},     # older: superseded
                {"id": "v0", "switch": "agent.tree_search", "on": True, "decision": "reject"},
                {"id": "x", "switch": "agent.code_mode", "on": True, "decision": "reject"}]       # not a strategy
    view = L.view_of(verdicts, {"ok": True, "lost": []})
    assert view.barred_in(A.HARNESS) == {"lean"} and view.barred_in(A.SEARCH) == {A.TREE_SEARCH}
    assert view.proven_in(A.SEARCH) == {A.BEST_OF_N} and view.proven_in(A.HARNESS) == set()
    assert not view.selector_rejected and not view.explore_stop and not view.revert and len(view.reasons) == 3


def test_the_selector_rejected_and_a_lost_case_stop_it():
    view = L.view_of([{"id": "s", "switch": L.SELECTOR_SWITCH, "on": True, "decision": "reject"}],
                     {"ok": False, "lost": [{"case_id": "a"}, {"case_id": "b"}]})
    assert view.selector_rejected.startswith("the A/B of lab.strategy_selector was rejected")
    assert view.explore_stop == view.revert == "the last release gate lost 2 conquered cases"


def test_the_ledger_is_read_from_the_lab_files_and_cached(tmp_path):
    from engine.agents.lab.lab_files import LabFiles

    L.forget()
    files = LabFiles(tmp_path, "u1")
    files.write_verdict({"format": 1, "id": "ab1", "switch": "agent.best_of_n", "on": "on", "decision": "reject"})
    clock = [100.0]
    view = L.read(tmp_path, "u1", clock=lambda: clock[0])
    assert view.barred_in(A.SEARCH) == {A.BEST_OF_N}
    files.add_gate({"id": "g1", "ok": False, "lost": [{"case_id": "a"}]})
    assert not L.read(tmp_path, "u1", clock=lambda: clock[0]).explore_stop          # cached
    clock[0] += L.CACHE_S + 1
    assert L.read(tmp_path, "u1", clock=lambda: clock[0]).explore_stop               # read again
    assert L.read(None, "u1").barred == {} and L.read(tmp_path / "nothing", None).barred == {}
    L.forget()


# --------------------------------------------------------------------------- #
# The arms of a turn and the entries read
# --------------------------------------------------------------------------- #

def test_route_and_turn_arms():
    normal = SimpleNamespace(effort="normal")
    assert A.route_arm(normal, "normal") == A.NORMAL and A.route_arm(normal, "deep") == A.DEEP
    assert A.route_arm(SimpleNamespace(effort="deep"), "deep") == "estimated_deep"
    assert A.route_arm(None, "deep") == A.EXPLICIT
    parts = {}
    recorder = SimpleNamespace(set_part=parts.__setitem__, part=parts.get)
    A.mark_turn(recorder, route=A.DEEP, search=A.BEST_OF_N, heavy=False)
    loop = SimpleNamespace(tool_log=[("read_file", True), ("delegate_parallel", False), ("arena", True)])
    assert A.turn_arms(recorder, loop, "lean") == {
        A.ROUTE: A.DEEP, A.SEARCH: A.BEST_OF_N, A.HEAVY: A.OFF, A.HARNESS: "lean",
        A.DELEGATION: A.USED, A.TEAM: A.UNUSED, A.ARENA: A.USED}
    A.mark_turn(None, route="x", search="y", heavy=True)                # never raises


def test_solution_cost_entries_carry_the_arms_and_select_reads_one_key(tmp_path):
    from engine.agents.runs import solution_cost as C

    loop = SimpleNamespace(_config=SimpleNamespace(coding=True, model=SimpleNamespace(name="m")), tool_log=[],
                           assist=None, prompt_tokens=1, output_tokens=2, last_test_ok=True, stop_reason="")
    entry = C.turn_entry(loop, "finished", None, 120.0, "full", "r1", kind="bug", machine="gpu8",
                         arms={A.ROUTE: A.NORMAL})
    assert (entry["kind"], entry["machine"], entry["arms"]) == ("bug", "gpu8", {A.ROUTE: A.NORMAL})
    store = C.SolutionCostStore(tmp_path / "solution_costs.json")
    for model, machine, kind, outcome in (("m", "gpu8", "bug", "accepted"), ("m", "gpu8", "bug", "no_change"),
                                          ("m", "gpu8", "change", "failed"), ("m", "gpu0", "bug", "failed"),
                                          ("other", "gpu8", "bug", "accepted"), ("m", "gpu8", "bug", "failed")):
        store.record({"model": model, "machine": machine, "kind": kind, "outcome": outcome, "seconds": 60,
                      "arms": {A.HARNESS: "full"}})
    picked = C.SolutionCostStore(tmp_path / "solution_costs.json").select("m", "gpu8", "bug")
    assert [e["outcome"] for e in picked] == ["accepted", "failed"]
    assert picked[0] == {"outcome": "accepted", "seconds": 60, "arms": {A.HARNESS: "full"},
                         "after_delivery": "unknown"}                     # EV-7: no signal after delivery
    saved = json.loads((tmp_path / "solution_costs.json").read_text())["entries"]
    saved.append({"model": "m", "outcome": "accepted", "seconds": 60})     # an entry of an earlier version
    (tmp_path / "solution_costs.json").write_text(json.dumps({"version": 1, "entries": saved}))
    assert len(C.SolutionCostStore(tmp_path / "solution_costs.json").select("m", "gpu8", "bug")) == 2   # never read
