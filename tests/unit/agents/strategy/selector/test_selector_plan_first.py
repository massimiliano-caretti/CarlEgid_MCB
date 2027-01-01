"""
LAB-2b, the plan-first arm of the strategy selector (engine/agents/strategy/selector/, EV26-01): plan first (the turn's
plan gate: no file written before update_todos holds the plan) against direct work.

  - every coding turn records the arm it ran with (direct | plan_first | explicit), switch on or off;
  - off, the procedure gates are those of today (no plan, no pick);
  - on with sparse data, today's rule is the baseline (direct, or plan first on a task marked for a plan);
  - on with data favouring plan first (or direct), that arm; exploration only towards plan first;
  - never on an important turn, a turn whose plan mode / effort / strategy the user chose, a short request;
  - through the real ChatRunner: off and on without data send the same requests; on with plan first measured better
    the turn gets the plan note, the write before the plan is refused, and the entry measures plan_first.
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
from engine.agents.strategy.selector import scoring

LONG = ("Fix the bug in calc.py: average() crashes on an empty list, it should return 0.0 instead; keep the other "
        "functions as they are and run the tests of the project afterwards")
SHORT = "Fix average() in calc.py"


@pytest.fixture(autouse=True)
def fresh_stores():
    solution_cost.forget_stores()
    ledger_feed.forget()
    yield
    solution_cost.forget_stores()
    ledger_feed.forget()


def make(tmp_path, *, on=True, share=0.0, text=LONG, suggest_plan=False, plan_gate=True, effort_decision="normal",
         run_id="run-1", **request):
    settings = SimpleNamespace(
        agent=SimpleNamespace(harness="full", strategy_overrides={}, best_of_n="auto", tree_search="off",
                              plan_gate=plan_gate, initial_analysis_min_words=20),
        lab=SimpleNamespace(strategy_selector=on, strategy_explore_share=share),
        paths=SimpleNamespace(data_dir=str(tmp_path)))
    services = SimpleNamespace(settings=settings, memory_planner=None)
    recorder = SimpleNamespace(events=[], parts={}, run_id=run_id)
    recorder.decision = lambda kind, text="", **data: recorder.events.append({"type": kind, "text": text, **data})
    recorder.set_part = recorder.parts.__setitem__
    decision = SimpleNamespace(effort=effort_decision, score=0, reason="bug_fix", suggest_plan=suggest_plan)
    turn = SimpleNamespace(
        coding_task=True, recorder=recorder, plan_turn=False, fast=False, user_text=text, deep=False,
        model=SimpleNamespace(name="m", prompt_family=""), complex_task=False, classification=None,
        effort_decision=decision if effort_decision else None,
        tool_context=SimpleNamespace(effort="normal", verification_level="standard"),
        delegation_turn=SimpleNamespace(effort="normal"))
    return services, turn, ChatTurnRequest(conversation_id="c", message=text, effort="normal", **request)


def seed(services, arm, verified, failed, seconds, dimension=A.PLAN, model="m", text=LONG):
    from engine.agents.strategy.strategy_budget import current_machine

    machine = asyncio.run(current_machine(services))
    store = solution_cost.store_for(services)
    kind = strategy_overrides.task_kind(text)
    total = verified + failed
    for i in range(total):                                      # the failures spread among the successes, in time
        outcome = "accepted" if (i + 1) * verified // total > i * verified // total else "failed"
        store.record({"model": model, "machine": machine, "kind": kind, "outcome": outcome, "seconds": seconds,
                      "arms": {dimension: arm}})


def prove(data_dir, on: bool, verdict_id="keep-plan"):
    """A paired lab A/B of agent.plan_gate that kept plan first (on) or direct work (off): LAB-2c step 0."""
    from engine.agents.lab.lab_files import LabFiles

    LabFiles(data_dir, None).write_verdict({"format": 1, "id": verdict_id, "switch": "agent.plan_gate", "on": on,
                                            "decision": "keep"})
    ledger_feed.forget()


def planned(services, turn, request):
    plan = asyncio.run(P.plan_turn(services, turn, request, {}))
    if plan is not None:
        P.end_turn(plan)
    return plan


def favour(services, winner, loser, **kwargs):
    seed(services, loser, 4, 12, 900, **kwargs)
    seed(services, winner, 15, 1, 300, **kwargs)
    prove(services.settings.paths.data_dir, winner == A.PLAN_FIRST, verdict_id=f"keep-{winner}")


# --------------------------------------------------------------------------- #
# The arm, recorded on every coding turn
# --------------------------------------------------------------------------- #

def test_the_plan_arm_is_recorded_and_scored_except_the_users_plan_mode():
    assert A.plan_arm(user_plan=False, planned=True) == A.PLAN_FIRST
    assert A.plan_arm(user_plan=False, planned=False) == A.DIRECT
    assert A.plan_arm(user_plan=True, planned=False) == A.EXPLICIT
    recorder = SimpleNamespace(part=lambda name: {A.ROUTE: A.NORMAL})
    loop = SimpleNamespace(tool_log=[("update_todos", True)], plan_arm=A.PLAN_FIRST)
    assert A.turn_arms(recorder, loop, "full")[A.PLAN] == A.PLAN_FIRST
    assert A.PLAN not in A.turn_arms(recorder, SimpleNamespace(tool_log=[]), "full")      # not marked: not recorded
    entries = [{"outcome": "accepted", "seconds": 60, "arms": {A.PLAN: A.PLAN_FIRST}},
               {"outcome": "failed", "seconds": 60, "arms": {A.PLAN: A.DIRECT}},
               {"outcome": "accepted", "seconds": 60, "arms": {A.PLAN: A.EXPLICIT}}]
    found = scoring.buckets(entries)[A.PLAN]
    assert set(found) == {A.PLAN_FIRST, A.DIRECT}                                      # explicit: never compared
    assert ledger_feed.view_of([{"switch": "agent.plan_gate", "decision": "reject", "on": True}],
                               None).barred_in(A.PLAN) == {A.PLAN_FIRST}


# --------------------------------------------------------------------------- #
# The selector's choice
# --------------------------------------------------------------------------- #

def test_off_makes_no_plan_and_sparse_data_keeps_todays_rule(tmp_path):
    services, turn, request = make(tmp_path, on=False)
    assert planned(services, turn, request) is None
    services, turn, request = make(tmp_path)
    seed(services, A.PLAN_FIRST, 3, 0, 300)                       # 3 turns: fewer than the 8 needed
    prove(tmp_path, True)
    plan = planned(services, turn, request)
    pick = plan.picks[A.PLAN]
    assert (pick.arm, pick.baseline, pick.changed) == (A.DIRECT, A.DIRECT, False)
    assert "not enough samples" in pick.reason
    assert plan.plan_first(False) is False
    services, turn, request = make(tmp_path, suggest_plan=True)    # a task marked for a plan: plan first is today's
    plan = planned(services, turn, request)
    assert plan.picks[A.PLAN].baseline == A.PLAN_FIRST and plan.plan_first(True) is True


def test_measured_data_picks_plan_first_or_direct(tmp_path):
    services, turn, request = make(tmp_path)
    favour(services, A.PLAN_FIRST, A.DIRECT)
    plan = planned(services, turn, request)
    assert plan.picks[A.PLAN].arm == A.PLAN_FIRST and plan.plan_first(False) is True
    assert "plan plan_first" in turn.recorder.events[0]["text"]
    assert turn.recorder.parts[P.PART]["picks"][A.PLAN]["evidence"]["candidate"]["verified"] == 15
    services, turn, request = make(tmp_path, suggest_plan=True)
    favour(services, A.DIRECT, A.PLAN_FIRST, model="m2")           # another model's turns never count for this one
    assert planned(services, turn, request).plan_first(True) is True
    services, turn, request = make(tmp_path, suggest_plan=True)
    turn.model.name = "m2"
    plan = planned(services, turn, request)
    assert plan.picks[A.PLAN].arm == A.DIRECT and plan.plan_first(True) is False


def test_never_on_an_important_or_user_chosen_turn_a_short_request_or_with_the_gate_off(tmp_path):
    for options in ({"regenerate": True}, {"plan_approved": True}, {"fast_mode": True}, {"harness": "lean"}):
        services, turn, request = make(tmp_path, **options)
        favour(services, A.PLAN_FIRST, A.DIRECT)
        plan = planned(services, turn, request)
        assert plan.important and plan.plan_first(False) is False, options
        solution_cost.forget_stores()
    services, turn, request = make(tmp_path, effort_decision=None)    # the user chose the effort
    favour(services, A.PLAN_FIRST, A.DIRECT)
    plan = planned(services, turn, request)
    assert plan.important == "the user chose the effort" and plan.plan_first(False) is False
    services, turn, request = make(tmp_path, text=SHORT)
    favour(services, A.PLAN_FIRST, A.DIRECT, text=SHORT)
    assert A.PLAN not in planned(services, turn, request).picks       # a short request: today's rule alone
    services, turn, request = make(tmp_path, plan_gate=False)
    plan = planned(services, turn, request)
    assert plan.picks[A.PLAN].arm == A.DIRECT and plan.plan_first(False) is False   # plan first is not allowed
    services, turn, request = make(tmp_path, resume_note="resumed")
    assert A.PLAN not in planned(services, turn, request).picks


def test_exploration_goes_towards_plan_first_only_and_never_on_an_important_turn(tmp_path):
    lucky = next(f"run-{n}" for n in range(10_000) if P.explore_roll(f"run-{n}") < 0.2)
    services, turn, request = make(tmp_path, share=0.2, run_id=lucky)
    assert not planned(services, turn, request).explored         # plan first never kept by a paired A/B: not tried
    prove(tmp_path, True)
    services, turn, request = make(tmp_path, share=0.2, run_id=lucky)
    seed(services, A.DEEP, 1, 1, 600, dimension=A.ROUTE)          # the other strategies already have turns
    seed(services, A.BEST_OF_N, 1, 1, 600, dimension=A.SEARCH)
    plan = planned(services, turn, request)
    assert plan.explored == A.PLAN and plan.picks[A.PLAN].explored and plan.plan_first(False) is True
    services, turn, request = make(tmp_path, share=0.2, run_id=lucky, suggest_plan=True)
    plan = planned(services, turn, request)
    assert plan.explored != A.PLAN and plan.plan_first(True) is True   # never explored towards less planning
    services, turn, request = make(tmp_path, share=0.2, run_id=lucky, regenerate=True)
    assert not planned(services, turn, request).explored


# --------------------------------------------------------------------------- #
# Applied by the procedure gates
# --------------------------------------------------------------------------- #

def gates_turn(strategy_plan=None, *, suggest_plan=False, plan_turn=False, **request):
    from engine.agents.chat.turn_phases.loop_run import _procedure_gates

    notes: list[str] = []
    loop = SimpleNamespace(_tools={"update_todos": None, "write_file": None}, _hidden_tools={}, procedure=None,
                           add_note=notes.append)
    services = SimpleNamespace(settings=SimpleNamespace(agent=SimpleNamespace(
        plan_gate=True, untested_edits_limit=0, missing_library_gate=False, project_requests=False,
        python_executable="")))
    turn = SimpleNamespace(coding_task=True, plan_turn=plan_turn, strategy_plan=strategy_plan, loop=loop,
                           effort_decision=SimpleNamespace(suggest_plan=suggest_plan), read_only_request=False,
                           tool_context=SimpleNamespace(services=services, project_root=None), user_text="x",
                           conversation_id="c", project_root=None, conversation=None, project_read_only=False)
    req = SimpleNamespace(**{"plan_mode": False, "plan_approved": False, "resume_note": "", "restricted": True,
                             "user_id": None, **request})
    _procedure_gates(services, turn, req, False)
    return loop, notes


def test_the_procedure_gates_apply_the_pick_and_mark_the_arm():
    from engine.coding.strategies.procedure_gates import PLAN_NOTE

    loop, notes = gates_turn()                                              # off: today's rule
    assert loop.procedure is None and loop.plan_arm == A.DIRECT and PLAN_NOTE not in notes
    loop, notes = gates_turn(suggest_plan=True)
    assert loop.procedure.plan_required and loop.plan_arm == A.PLAN_FIRST and PLAN_NOTE in notes
    first = SimpleNamespace(plan_first=lambda default: True)
    loop, notes = gates_turn(first)
    assert loop.procedure.plan_required and loop.plan_arm == A.PLAN_FIRST and PLAN_NOTE in notes
    direct = SimpleNamespace(plan_first=lambda default: False)
    loop, notes = gates_turn(direct, suggest_plan=True)
    assert loop.procedure is None and loop.plan_arm == A.DIRECT
    loop, notes = gates_turn(first, plan_approved=True)                     # the user's approved plan: never changed
    assert loop.procedure is None and loop.plan_arm == A.EXPLICIT
    loop, notes = gates_turn(first, plan_turn=True, plan_mode=True)
    assert loop.plan_arm == A.EXPLICIT and not notes


# --------------------------------------------------------------------------- #
# Through the real ChatRunner
# --------------------------------------------------------------------------- #

def run_turn(services, tmp_path, name, script):
    """One coding turn with effort auto: the requests sent, the decisions and the solution-cost entry."""
    from engine.agents.chat.runner import ChatTurnRequest as Request
    from tests.unit.agents.strategy.test_requirements_attempts import drain
    from tests.unit.agents.chat.test_workflow_examples import MODEL, make_project, runner_with_small_model
    from tests.unit.agents.strategy.test_strategy_overrides import normalized

    project = make_project(tmp_path / name)
    runner, fake, _ = runner_with_small_model(services, project, enabled=False)
    fake.scripts = list(script)
    sent: list[dict] = []
    stream = fake.chat_stream

    def recording_stream(model_name, messages, tools=None, think=None, options=None, **kwargs):
        sent.append({"think": think, "tools": [t["function"]["name"] for t in tools or []],
                     "messages": [normalized(str(m.get("content")), project) for m in messages]})
        return stream(model_name, messages, tools=tools, think=think, options=options, **kwargs)

    services.ollama.chat_stream = recording_stream

    async def scenario():
        conversation = services.conversations.create_conversation(model=MODEL)
        services.conversations.update_conversation(conversation["id"], code_folder=str(project))
        services.permissions.set_full_access(conversation["id"], True)
        await drain(runner.stream_turn(Request(conversation_id=conversation["id"], message=LONG, model=MODEL,
                                               language="en", effort="auto")))
        await asyncio.gather(*runner._background, return_exceptions=True)
        latest = runner.task_store.latest_run(conversation["id"])
        decisions = [e for e in runner.task_store.events(latest["id"]) if e["kind"] == "decision"]
        assert gate.current() is None
        return {"sent": sent, "decisions": decisions, "project": project}

    return asyncio.run(scenario())


def test_chat_runner_off_records_the_arm_on_without_data_is_identical_and_plan_first_when_measured(services, tmp_path):
    from engine.coding.strategies.procedure_gates import PLAN_NOTE, PLAN_REFUSAL
    from tests.unit.agents.chat.test_workflow_examples import FIXED, MODEL, call, fix_script

    services.settings.agent.best_of_n = "off"                    # the scripted model plays one attempt
    off = run_turn(services, tmp_path, "off", fix_script())
    entry, = solution_cost.store_for(services).entries()
    assert entry["arms"][A.PLAN] == A.DIRECT and entry["model"] == MODEL
    assert not any(d.get("type") == "strategy_selector" for d in off["decisions"])

    services.settings.lab.strategy_selector = True
    services.settings.lab.strategy_explore_share = 0.0
    solution_cost.forget_stores()
    on = run_turn(services, tmp_path, "on", fix_script())
    assert on["sent"] == off["sent"]                             # sparse data: today's behaviour, request for request
    selected, = [d for d in on["decisions"] if d.get("type") == "strategy_selector"]
    assert selected["picks"][A.PLAN]["arm"] == A.DIRECT and not any(PLAN_NOTE in m for s in on["sent"]
                                                                   for m in s["messages"])

    solution_cost.forget_stores()
    from engine.agents.strategy.strategy_budget import current_machine
    machine = asyncio.run(current_machine(services))
    store = solution_cost.store_for(services)
    kind = strategy_overrides.task_kind(LONG)
    for arm, verified, failed, seconds in ((A.DIRECT, 4, 12, 900), (A.PLAN_FIRST, 15, 1, 300)):
        for i in range(verified + failed):
            accepted = (i + 1) * verified // (verified + failed) > i * verified // (verified + failed)
            store.record({"model": MODEL, "machine": machine, "kind": kind, "outcome": "accepted" if accepted else
                          "failed", "seconds": seconds, "arms": {A.PLAN: arm}})
    prove(services.settings.paths.data_dir, True)
    write_first = [call("write_file", path="calc.py", content=FIXED),
                   call("update_todos", items=[{"text": "fix average() in calc.py", "status": "in_progress"},
                                               {"text": "run the tests", "status": "pending"}]),
                   *fix_script()]
    first = run_turn(services, tmp_path, "first", write_first)
    selected, = [d for d in first["decisions"] if d.get("type") == "strategy_selector"]
    assert selected["picks"][A.PLAN]["arm"] == A.PLAN_FIRST and "plan plan_first" in selected["text"]
    messages = [m for s in first["sent"] for m in s["messages"]]
    assert any(PLAN_NOTE in m for m in messages)                 # the plan before the edits
    assert any(PLAN_REFUSAL[:40] in m for m in messages)          # the write before the plan: refused, not run
    assert (first["project"] / "calc.py").read_text() == FIXED    # written after the plan
    newest = solution_cost.store_for(services).entries()[-1]
    assert newest["arms"][A.PLAN] == A.PLAN_FIRST
