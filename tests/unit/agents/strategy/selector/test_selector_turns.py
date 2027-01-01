"""
The strategy selector through the real ChatRunner (LAB-2), two coding turns per chat with an automatic effort:

  - off, every coding turn still records its arms (kind, machine, route, harness, search, agents) for the selector;
  - on without data (and no exploration) the model receives byte-identical requests: the old behaviour is the
    fallback, the plan is a decision of the run, and the plan leaves the turn's scope;
  - on with the deeper route measured better, the turn runs deep (thorough verification) and the next turn
    of the same chat works.
"""

from __future__ import annotations

import asyncio

import pytest

from engine.agents.runs import solution_cost
from engine.agents.strategy.selector import arms as A
from engine.agents.strategy.selector import gate, ledger_feed


@pytest.fixture(autouse=True)
def fresh_stores():
    solution_cost.forget_stores()
    ledger_feed.forget()
    yield
    solution_cost.forget_stores()
    ledger_feed.forget()


def run_auto_turns(services, tmp_path, name, messages):
    """Coding turns with effort auto (the interface's default): per turn the requests sent and the decisions."""
    from engine.agents.chat.runner import ChatTurnRequest
    from tests.unit.agents.strategy.test_requirements_attempts import drain
    from tests.unit.agents.chat.test_workflow_examples import MODEL, make_project, runner_with_small_model
    from tests.unit.agents.strategy.test_strategy_overrides import normalized

    project = make_project(tmp_path / name)
    runner, fake, _ = runner_with_small_model(services, project, enabled=False)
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
        turns = []
        for message in messages:
            mark = len(sent)
            await drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation["id"], message=message,
                                                           model=MODEL, language="en", effort="auto")))
            await asyncio.gather(*runner._background, return_exceptions=True)
            latest = runner.task_store.latest_run(conversation["id"])
            decisions = [e for e in runner.task_store.events(latest["id"]) if e["kind"] == "decision"]
            turns.append({"sent": sent[mark:], "decisions": decisions})
        assert gate.current() is None                            # the plan leaves with the turn
        return turns

    return asyncio.run(scenario())


def of_type(turn, kind):
    return [d for d in turn["decisions"] if d.get("type") == kind]


def test_off_measures_the_arms_and_on_without_data_sends_the_same_requests(services, tmp_path):
    from tests.unit.agents.chat.test_workflow_examples import FIRST, MODEL, SECOND

    services.settings.agent.best_of_n = "off"                    # the scripted model plays one attempt
    off = run_auto_turns(services, tmp_path, "off", [FIRST, SECOND])
    entries = solution_cost.store_for(services).entries()
    assert len(entries) == 2 and not any(of_type(turn, "strategy_selector") for turn in off)
    for entry in entries:
        assert entry["model"] == MODEL and entry["kind"] == "bug" and entry["machine"]
        assert entry["arms"][A.ROUTE] == A.NORMAL and entry["arms"][A.HARNESS] == "full"
        assert entry["arms"][A.SEARCH] == A.NONE and entry["arms"][A.HEAVY] == A.OFF
        assert entry["arms"][A.DELEGATION] == A.UNUSED and entry["arms"][A.ARENA] == A.UNUSED

    services.settings.lab.strategy_selector = True
    services.settings.lab.strategy_explore_share = 0.0
    solution_cost.forget_stores()
    on = run_auto_turns(services, tmp_path, "on", [FIRST, SECOND])
    for before, after in zip(off, on):
        assert before["sent"] == after["sent"]                   # the old behaviour, request for request
        plan, = of_type(after, "strategy_selector")
        assert "keep the usual strategies" in plan["text"] and plan["task_kind"] == "bug"


def test_a_measured_deeper_route_runs_deep_and_the_next_turn_works(services, tmp_path):
    from engine.agents.strategy.strategy_budget import current_machine
    from tests.unit.agents.chat.test_workflow_examples import FIRST, MODEL, SECOND

    services.settings.agent.best_of_n = "off"
    services.settings.lab.strategy_selector = True
    services.settings.lab.strategy_explore_share = 0.0
    machine = asyncio.run(current_machine(services))
    store = solution_cost.store_for(services)
    for arm, verified, failed, seconds in ((A.NORMAL, 4, 12, 900), (A.DEEP, 15, 1, 300)):
        for i in range(verified + failed):
            accepted = (i + 1) * verified // (verified + failed) > i * verified // (verified + failed)
            store.record({"model": MODEL, "machine": machine, "kind": "bug", "outcome": "accepted" if accepted else
                          "failed", "seconds": seconds, "arms": {A.ROUTE: arm}})
    from engine.agents.lab.lab_files import LabFiles
    from engine.agents.strategy.selector import ledger_feed

    LabFiles(services.settings.paths.data_dir, None).write_verdict(      # LAB-2c: route deep kept by a paired A/B
        {"format": 1, "id": "keep-deep", "switch": "lab.strategy_force.route", "on": "deep", "decision": "keep"})
    ledger_feed.forget()
    first, second = run_auto_turns(services, tmp_path, "deep", [FIRST, SECOND])
    for turn in (first, second):
        plan, = of_type(turn, "strategy_selector")
        assert "route deep" in plan["text"] and plan["picks"]["route"]["arm"] == A.DEEP
        assert of_type(turn, "verification_level")[0]["level"] == "thorough"
        assert turn["sent"]                                        # the turn ran (this model cannot think)
    routes = [e["arms"][A.ROUTE] for e in solution_cost.store_for(services).entries()[-2:]]
    assert routes == [A.DEEP, A.DEEP]                             # measured as the arm they ran with


def test_the_labs_forced_route_runs_deep_with_the_selector_off(services, tmp_path):
    """LAB-2c: the pseudo-switch lab.strategy_force.route (set only by lab_ab.py's isolated engine) forces the arm
    on every coding turn, the selector itself off; the entry measures the arm it ran with."""
    from tests.unit.agents.chat.test_workflow_examples import FIRST

    services.settings.agent.best_of_n = "off"
    assert services.settings.lab.strategy_selector is False
    services.settings.lab.strategy_force = {"route": "deep", "delegation": "", "team": "", "arena": "unused"}
    try:
        turn, = run_auto_turns(services, tmp_path, "forced", [FIRST])
    finally:
        services.settings.lab.strategy_force = {"route": "", "delegation": "", "team": "", "arena": ""}
    plan, = of_type(turn, "strategy_selector")
    assert plan["picks"]["route"]["arm"] == A.DEEP and "forced by the lab's A/B" in plan["picks"]["route"]["reason"]
    assert plan["forced"] == {"route": "deep", "arena": "unused"} and plan["agents"]["arena"]["blocked"] is True
    assert of_type(turn, "verification_level")[0]["level"] == "thorough"
    assert solution_cost.store_for(services).entries()[-1]["arms"][A.ROUTE] == A.DEEP
