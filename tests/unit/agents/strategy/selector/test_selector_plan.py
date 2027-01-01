"""
The strategy plan of a coding turn (LAB-2, engine/agents/strategy/selector/plan.py, gate.py):

  - off, or without data, the turn keeps every strategy of the old behaviour;
  - a measured win applies only with a paired lab A/B behind its arm (LAB-2c: the route raised to deep before the
    turn's context, harness auto's profile);
  - the safe exploration: a bounded deterministic share, one strategy, the less measured arm, never on an important
    turn, a replay, a barred arm, or while the release gate lost a case;
  - the gate of the extra agents: refused only when measured not to pay, in the main agent, with the switch on;
  - best-of-N run in the plan's mode (ModeView).
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from engine.agents.chat.request import ChatTurnRequest
from engine.agents.runs import solution_cost
from engine.agents.strategy import strategy_overrides
from engine.agents.strategy.selector import arms as A
from engine.agents.strategy.selector import gate, ledger_feed, plan as P

TEXT = "Fix the bug in calc.py: average() crashes on an empty list"


@pytest.fixture(autouse=True)
def fresh_stores():
    solution_cost.forget_stores()
    ledger_feed.forget()
    yield
    solution_cost.forget_stores()
    ledger_feed.forget()


def make(tmp_path, *, on=True, share=0.0, harness="full", effort_decision="normal", run_id="run-1", **request):
    settings = SimpleNamespace(
        agent=SimpleNamespace(harness=harness, strategy_overrides={}, best_of_n="auto", tree_search="off"),
        lab=SimpleNamespace(strategy_selector=on, strategy_explore_share=share),
        paths=SimpleNamespace(data_dir=str(tmp_path)))
    services = SimpleNamespace(settings=settings, memory_planner=None)
    recorder = SimpleNamespace(events=[], parts={}, run_id=run_id)
    recorder.decision = lambda kind, text="", **data: recorder.events.append({"type": kind, "text": text, **data})
    recorder.set_part = recorder.parts.__setitem__
    turn = SimpleNamespace(
        coding_task=True, recorder=recorder, plan_turn=False, fast=False, user_text=TEXT, deep=False,
        model=SimpleNamespace(name="m", prompt_family=""), complex_task=False, classification=None,
        effort_decision=SimpleNamespace(effort=effort_decision, score=0, reason="bug_fix") if effort_decision else None,
        tool_context=SimpleNamespace(effort="normal", verification_level="standard"),
        delegation_turn=SimpleNamespace(effort="normal"))
    req = ChatTurnRequest(conversation_id="c", message=TEXT, effort="normal", **request)
    return services, turn, req


def seed(services, dimension, arm, verified, failed, seconds):
    from engine.agents.strategy.strategy_budget import current_machine

    machine = asyncio.run(current_machine(services))
    store = solution_cost.store_for(services)
    kind = strategy_overrides.task_kind(TEXT)
    total = verified + failed
    for i in range(total):                                      # the failures spread among the successes, in time
        outcome = "accepted" if (i + 1) * verified // total > i * verified // total else "failed"
        store.record({"model": "m", "machine": machine, "kind": kind, "outcome": outcome, "seconds": seconds,
                      "arms": {dimension: arm}})


def prove(tmp_path, switch, on, verdict_id="keep1", decision="keep"):
    """A paired lab A/B that kept the arm (LAB-2c step 0: allow by evidence)."""
    from engine.agents.lab.lab_files import LabFiles

    LabFiles(tmp_path, None).write_verdict({"format": 1, "id": verdict_id, "switch": switch, "on": on,
                                            "decision": decision})
    ledger_feed.forget()


def planned(services, turn, request):
    plan = asyncio.run(P.plan_turn(services, turn, request, {}))
    if plan is not None:
        P.end_turn(plan)
    return plan


def run_id_rolling(below: float, at_least: float = 0.0) -> str:
    return next(f"run-{n}" for n in range(10_000) if at_least <= P.explore_roll(f"run-{n}") < below)


# --------------------------------------------------------------------------- #
# Baselines and measured choices
# --------------------------------------------------------------------------- #

def test_off_or_not_coding_makes_no_plan(tmp_path):
    services, turn, request = make(tmp_path, on=False)
    assert planned(services, turn, request) is None
    services, turn, request = make(tmp_path)
    turn.coding_task = False
    assert planned(services, turn, request) is None and not turn.recorder.events


def test_without_data_every_strategy_is_the_old_one(tmp_path):
    services, turn, request = make(tmp_path)

    async def scenario():                                            # the plan lives in the turn's task
        plan = await P.plan_turn(services, turn, request, {})
        inside = gate.current()
        P.end_turn(plan)
        return plan, inside, gate.current()

    plan, inside, after = asyncio.run(scenario())
    assert inside is plan and after is None                          # the turn's scope
    assert plan.picks[A.ROUTE].arm == A.NORMAL and not plan.picks[A.ROUTE].changed
    assert plan.search_mode() is None and plan.harness is None and not plan.explored
    assert not any(v.blocked for v in plan.agents.values())
    assert (request.effort, turn.deep, turn.tool_context.verification_level) == ("normal", False, "standard")
    decision, = turn.recorder.events
    assert decision["type"] == "strategy_selector" and "keep the usual strategies" in decision["text"]
    assert turn.recorder.parts[P.PART]["task_kind"] == strategy_overrides.task_kind(TEXT)


def test_a_measured_deeper_route_raises_the_turn_before_its_context(tmp_path):
    services, turn, request = make(tmp_path)
    seed(services, A.ROUTE, A.NORMAL, 4, 12, 900)
    seed(services, A.ROUTE, A.DEEP, 15, 1, 400)
    unproven = planned(services, turn, request)                       # no paired A/B of route deep: never chosen
    assert not unproven.picks[A.ROUTE].changed and "no paired lab A/B" in unproven.picks[A.ROUTE].reason
    services, turn, request = make(tmp_path)
    prove(tmp_path, "lab.strategy_force.route", "deep")
    plan = planned(services, turn, request)
    assert plan.picks[A.ROUTE].arm == A.DEEP and "verified solutions per hour" in plan.picks[A.ROUTE].reason
    assert (request.effort, turn.deep, turn.tool_context.effort, turn.delegation_turn.effort) == ("deep", True, "deep",
                                                                                                 "deep")
    assert turn.tool_context.verification_level == "thorough" and turn.complex_task is True
    assert turn.classification.effort == "deep"
    assert "route deep" in turn.recorder.events[0]["text"]


def test_an_important_turn_keeps_every_baseline(tmp_path):
    services, turn, request = make(tmp_path, share=0.2, run_id=run_id_rolling(0.2), regenerate=True)
    seed(services, A.ROUTE, A.NORMAL, 2, 8, 900)
    seed(services, A.ROUTE, A.DEEP, 9, 1, 400)
    seed(services, A.DELEGATION, A.USED, 1, 9, 1800)
    seed(services, A.DELEGATION, A.UNUSED, 8, 2, 400)
    plan = planned(services, turn, request)
    assert plan.important == "the user regenerates an answer" and not plan.explored
    assert not plan.picks[A.ROUTE].changed and request.effort == "normal" and plan.agents == {}
    explicit = make(tmp_path, effort_decision=None)
    assert P.important_reason(explicit[2], explicit[1]) == "the user chose the effort"


def test_harness_auto_measured_and_its_own_choice_without_data(tmp_path):
    services, turn, request = make(tmp_path, harness="auto")
    plan = planned(services, turn, request)
    assert plan.harness.profile == "full" and "not enough samples" in plan.harness.text      # harness_choice's own
    services, turn, request = make(tmp_path, harness="auto")
    seed(services, A.HARNESS, "full", 6, 14, 900)
    seed(services, A.HARNESS, "lean", 18, 2, 300)
    prove(tmp_path, "agent.harness", "lean")
    plan = planned(services, turn, request)
    assert plan.harness.profile == "lean" and "strategy selector" in plan.harness.text


# --------------------------------------------------------------------------- #
# Safe exploration
# --------------------------------------------------------------------------- #

def test_exploration_is_a_bounded_deterministic_share_of_one_strategy(tmp_path):
    assert P.explore_roll("abc") == P.explore_roll("abc") and 0 <= P.explore_roll("abc") < 1
    assert P.share_of(SimpleNamespace(lab=SimpleNamespace(strategy_explore_share=0.9))) == P.MAX_SHARE
    assert P.share_of(SimpleNamespace(lab=SimpleNamespace(strategy_explore_share="x"))) == 0.0
    services, turn, request = make(tmp_path, share=0.2, run_id=run_id_rolling(0.2))
    assert not planned(services, turn, request).explored               # no arm proven by a paired A/B: none tried
    prove(tmp_path, "lab.strategy_force.route", "deep")
    services, turn, request = make(tmp_path, share=0.2, run_id=run_id_rolling(0.2))
    plan = planned(services, turn, request)
    assert plan.explored == A.ROUTE and plan.picks[A.ROUTE].explored and request.effort == "deep"   # least measured
    assert plan.search_mode() is None                                                       # one strategy only
    services, turn, request = make(tmp_path, share=0.2, run_id=run_id_rolling(1.0, at_least=0.2))
    assert not planned(services, turn, request).explored and request.effort == "normal"


def test_exploration_prefers_the_less_measured_arm_and_stops_when_measured(tmp_path):
    prove(tmp_path, "lab.strategy_force.route", "deep")
    prove(tmp_path, "agent.best_of_n", "on", verdict_id="keep2", decision="no_gain")
    services, turn, request = make(tmp_path, share=0.2, run_id=run_id_rolling(0.2))
    seed(services, A.ROUTE, A.DEEP, 1, 2, 600)                  # route deep has 3 turns, best-of-N none
    plan = planned(services, turn, request)
    assert plan.explored == A.SEARCH and plan.search_mode() == A.BEST_OF_N
    services, turn, request = make(tmp_path, share=0.2, run_id=run_id_rolling(0.2))
    seed(services, A.ROUTE, A.DEEP, 20, 20, 600)               # both settled (>= 4 x 8 turns): nothing explored
    seed(services, A.SEARCH, A.BEST_OF_N, 20, 20, 600)
    seed(services, A.ROUTE, A.NORMAL, 20, 20, 600)
    assert not planned(services, turn, request).explored


def test_no_exploration_on_a_replay_a_barred_arm_or_after_a_lost_case(tmp_path):
    from engine.agents.lab.lab_files import LabFiles

    lucky = run_id_rolling(0.2)
    services, turn, request = make(tmp_path, share=0.2, run_id=lucky, permission_rules={})
    plan = planned(services, turn, request)
    assert plan.no_explore == "a replay or a scripted run" and not plan.explored and not plan.important
    files = LabFiles(tmp_path, None)
    files.write_verdict({"format": 1, "id": "ab1", "switch": "agent.best_of_n", "on": "on", "decision": "reject"})
    ledger_feed.forget()                                        # read again at once (else within a minute)
    services, turn, request = make(tmp_path, share=0.2, run_id=lucky)
    seed(services, A.ROUTE, A.DEEP, 20, 20, 600)               # route settled; best-of-N barred by its A/B
    plan = planned(services, turn, request)
    assert not plan.explored and any("rejected" in line for line in plan.ledger)
    ledger_feed.forget()
    files.add_gate({"id": "g1", "ok": False, "lost": [{"case_id": "x"}]})
    services, turn, request = make(tmp_path, share=0.2, run_id=lucky)
    plan = planned(services, turn, request)
    assert not plan.explored and "no exploration: the last release gate lost 1 conquered case" in plan.ledger
    ledger_feed.forget()
    files.write_verdict({"format": 1, "id": "ab2", "switch": "lab.strategy_selector", "on": True, "decision": "reject"})
    services, turn, request = make(tmp_path, share=0.2, run_id=lucky)
    assert planned(services, turn, request) is None
    assert turn.recorder.events[0]["text"].startswith("strategy selector off: the A/B of lab.strategy_selector")


# --------------------------------------------------------------------------- #
# The gate of the extra agents
# --------------------------------------------------------------------------- #

def test_an_extra_agent_that_does_not_pay_is_refused_in_the_main_agent_only(tmp_path):
    services, turn, request = make(tmp_path)
    seed(services, A.DELEGATION, A.USED, 1, 9, 1800)
    seed(services, A.DELEGATION, A.UNUSED, 8, 2, 400)
    prove(tmp_path, "lab.strategy_force.delegation", "unused")
    main = SimpleNamespace(services=services, agent_label=None)

    async def scenario():                                            # the tools run in the turn's task
        from engine.tools.orchestration.delegation import DelegateParallelTool

        plan = await P.plan_turn(services, turn, request, {})
        try:
            refusal = gate.extra_agent_refusal(main, A.DELEGATION)
            arena = gate.extra_agent_refusal(main, A.ARENA)
            helper = gate.extra_agent_refusal(SimpleNamespace(services=services, agent_label="coder"), A.DELEGATION)
            context = SimpleNamespace(services=services, agent_label=None, fork=False)
            result = await DelegateParallelTool().run({"tasks": [{"agent": "coder", "task": "x"}]}, context)
            services.settings.lab.strategy_selector = False
            off = gate.extra_agent_refusal(main, A.DELEGATION)
            services.settings.lab.strategy_selector = True
        finally:
            P.end_turn(plan)
        return refusal, arena, helper, result, off, gate.extra_agent_refusal(main, A.DELEGATION)

    refusal, arena, helper, result, off, after = asyncio.run(scenario())
    assert refusal.startswith("not started:") and "does not pay its cost" in refusal
    assert arena == "" and helper == ""                         # not measured: runs; a helper agent is never gated
    assert turn.recorder.events[-1]["text"].startswith("delegation not started")
    assert not result.ok and "not started" in result.output
    assert off == "" and after == ""                            # off: one attribute read; after the turn: no plan


def test_best_of_n_runs_in_the_plans_mode():
    from engine.agents.strategy.best_of_n import ModeView, trigger

    agent = SimpleNamespace(best_of_n="auto")
    loop = SimpleNamespace(modified_files=["a.py"])
    context = SimpleNamespace(project_root="/p", restricted=False, computer_access=True, plan_mode=False,
                              agent_label=None)
    assert trigger(agent, loop, context, "normal") == ""
    assert trigger(ModeView(agent, "on"), loop, context, "normal") == "on"
    assert trigger(ModeView(agent, "off"), loop, context, "deep") == "" and trigger(agent, loop, context, "deep")
    assert ModeView(SimpleNamespace(best_of_n_max_s=5), "on").best_of_n_max_s == 5
