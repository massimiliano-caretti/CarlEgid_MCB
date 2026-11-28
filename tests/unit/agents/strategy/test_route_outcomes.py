"""
Router escalation from outcomes (To-do list 3, X2: engine/agents/strategy/route_outcomes.py):

  - a failed fast-model turn (invalid tool calls, tool errors, stuck) or a "Regenerate" of its answer sends the next
    "auto" turn to the agent model; nothing else changes the router's choice (no exploration);
  - every run keeps its routing part (auto, model, reason, signals, outcome); signals: regenerate, manual switch,
    escalation; profile_runs.py --routing prints the misroute rate per router reason;
  - MULTI-TURN through the real ChatRunner and the real ModelRouter: fast turn with an invalid call -> escalated
    follow-up -> manual switch -> fast answer regenerated on the agent model; with router.outcome_escalation off the
    same conversation stays with the router's choice.
"""

from __future__ import annotations

import asyncio
import json
import sqlite3

import pytest

from engine.agents.strategy import route_outcomes as ro

FAST, AGENT = "m-fast", "m-agent"


# --------------------------------------------------------------------------- #
# Pure rules
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("outcome, status, cause", [
    ({"tool_calls": 3, "tool_errors": 0, "invalid_calls": 0}, "finished", None),
    ({"tool_calls": 3, "tool_errors": 0, "invalid_calls": 1, "unrecovered_calls": 1}, "finished", ro.CAUSE_INVALID),
    ({"tool_calls": 3, "tool_errors": 0, "invalid_calls": 2, "unrecovered_calls": 0}, "finished", None),  # recovered
    ({"tool_calls": 3, "tool_errors": 0, "invalid_calls": 1}, "finished", None),     # an older record: not counted
    ({"tool_calls": 4, "tool_errors": 1, "last_tool_failed": False}, "finished", None),         # 1 of 4, recovered
    ({"tool_calls": 4, "tool_errors": 1, "last_tool_failed": True}, "finished", ro.CAUSE_TOOL_ERRORS),
    ({"tool_calls": 4, "tool_errors": 2, "last_tool_failed": False}, "finished", ro.CAUSE_TOOL_ERRORS),  # half
    ({"tool_calls": 2, "tool_errors": 0}, "stuck", ro.CAUSE_STUCK),
    ({"tool_calls": 9, "tool_errors": 0}, "step_limit", ro.CAUSE_STUCK),
    ({}, "user_stop", None),
])
def test_failure_causes(outcome, status, cause):
    assert ro.failure_cause({"outcome": outcome, "status": status}) == cause


def test_escalation_only_after_the_fast_model():
    failed = {"model": FAST, "status": "stuck", "outcome": {}}
    assert ro.escalation(failed, False, FAST) == (ro.REASON_FAILED, ro.CAUSE_STUCK)
    assert ro.escalation({"model": FAST, "status": "finished"}, True, FAST) == (ro.REASON_REGENERATE, ro.REGENERATE)
    assert ro.escalation({**failed, "model": AGENT}, True, FAST) is None                 # the agent already answered
    assert ro.escalation({"model": FAST, "status": "finished", "outcome": {}}, False, FAST) is None
    assert ro.escalation({}, True, FAST) is None                                          # first turn


def test_signals_and_misroute_rates():
    auto_fast = ro.route_part(auto=True, model=FAST, reason="simple request")
    assert auto_fast["signals"] == [] and auto_fast["previous_auto"] is False
    manual = ro.route_part(auto=False, model=AGENT, reason="chosen", previous=auto_fast)
    assert manual["signals"] == [ro.MANUAL_SWITCH] and manual["previous_reason"] == "simple request"
    same = ro.route_part(auto=False, model=FAST, reason="chosen", previous=auto_fast)
    assert same["signals"] == []                                                          # chose the same model
    escalated = ro.route_part(auto=True, model=AGENT, reason=ro.REASON_REGENERATE, previous=auto_fast,
                              regenerate=True, escalated=ro.REGENERATE)
    assert escalated["signals"] == [ro.REGENERATE, ro.ESCALATION]

    parts = [auto_fast, ro.route_part(auto=True, model=FAST, reason="simple request"), escalated,
             ro.route_part(auto=True, model=AGENT, reason="multi-step task"), manual]
    table = ro.misroute_rates(parts)
    assert table["simple request"] == {"routed": 2, "misrouted": 2, "regenerate": 1, "manual_switch": 1, "correction": 0,
                                       "escalation": 1, "rate": 1.0}
    assert table["multi-step task"]["rate"] == 0.0
    assert table[ro.REASON_REGENERATE]["routed"] == 1


# --------------------------------------------------------------------------- #
# Multi-turn through the ChatRunner and the real router
# --------------------------------------------------------------------------- #

def runner_with_router(services, tmp_path):
    from engine.llm.catalogue.model_registry import ModelInfo
    from engine.llm.catalogue.model_router import ModelRouter
    from tests.unit.agents.chat.test_workflow_examples import make_project, runner_with_small_model

    runner, fake, _ = runner_with_small_model(services, make_project(tmp_path), enabled=False)
    models = {name: ModelInfo(name=name, capabilities=["tools"], context_length=8192, parameter_size="4.0B")
              for name in (FAST, AGENT)}

    async def get(name):
        return models.get(name)

    async def list_models():
        return list(models.values())

    services.models.get = get
    services.models.list_models = list_models
    services.settings.router.fast_model, services.settings.router.agent_model = FAST, AGENT
    services.router = ModelRouter(client=None, fast_model=FAST, agent_model=AGENT)
    used: list[str] = []
    stream = fake.chat_stream

    def chat_stream(model, messages, *args, **kwargs):
        used.append(model)
        return stream(model, messages, *args, **kwargs)

    services.ollama.chat_stream = chat_stream
    return runner, fake, used


def answer(text):
    return {"message": {"content": text}, "done": True}


def unknown_call():
    return {"message": {"content": "", "tool_calls": [{"function": {"name": "delete_everything", "arguments": {}}}]},
            "done": True}


def play(services, runner, fake, used, turns):
    """turns: (message, model, regenerate, scripts); returns the model of each turn's first request and the parts."""
    from engine.agents.chat.runner import ChatTurnRequest
    from tests.unit.agents.strategy.test_requirements_attempts import drain

    async def scenario():
        conversation = services.conversations.create_conversation(model="auto")
        firsts = []
        for message, model, regenerate, scripts in turns:
            fake.scripts = list(scripts)
            before = len(used)
            await drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation["id"], message=message,
                                                           model=model, regenerate=regenerate, language="en")))
            firsts.append(used[before] if len(used) > before else None)
        await asyncio.gather(*runner._background, return_exceptions=True)
        return conversation, firsts

    conversation, firsts = asyncio.run(scenario())
    runs = runner.task_store.runs(conversation["id"])
    parts = [runner.task_store.state(run["id"]).get("routing") for run in runs]
    events = [[e for e in runner.task_store.events(run["id"]) if e["kind"] == "decision"
               and e.get("type") in ("routing", "route_signal")] for run in runs]
    return firsts, parts, events


TURNS = [
    ("ciao", "auto", False, [unknown_call(), answer("Ciao!")]),            # simple -> fast; an invalid tool call
    ("what can you tell me about the weather patterns in the alps during spring", "auto", False,
     [answer("Spring in the Alps is variable.")]),                         # router: fast; escalated to the agent
    ("ok", FAST, False, [answer("Sure.")]),                                 # the user picks the other model by hand
    ("thanks", "auto", False, [answer("You're welcome.")]),                 # simple -> fast, a clean turn
    ("", "auto", True, [answer("You are welcome!")]),                       # the fast answer regenerated -> agent
]


def test_five_turns_escalate_record_signals_and_feed_the_report(services, tmp_path, capsys):
    runner, fake, used = runner_with_router(services, tmp_path)
    firsts, parts, events = play(services, runner, fake, used, TURNS)

    assert firsts == [FAST, AGENT, FAST, FAST, AGENT]
    assert parts[0]["auto"] and parts[0]["reason"] == "simple request" and parts[0]["outcome"]["invalid_calls"] == 1
    assert parts[0]["outcome"]["unrecovered_calls"] == 1                   # no usable call followed it
    assert parts[1]["escalated"] == ro.CAUSE_INVALID and parts[1]["reason"] == ro.REASON_FAILED
    assert parts[1]["signals"] == [ro.ESCALATION] and parts[1]["previous_model"] == FAST
    assert parts[2]["auto"] is False and parts[2]["signals"] == [ro.MANUAL_SWITCH]
    assert parts[2]["previous_reason"] == ro.REASON_FAILED
    assert parts[3]["reason"] == "simple request" and parts[3]["outcome"]["invalid_calls"] == 0
    assert parts[4]["escalated"] == ro.REGENERATE and parts[4]["signals"] == [ro.REGENERATE, ro.ESCALATION]
    assert all(p["outcome"]["stop"] for p in parts)
    signal_events = [e for run in events for e in run if e["type"] == "route_signal"]
    assert [e["signal"] for e in signal_events] == [ro.ESCALATION, ro.MANUAL_SWITCH, ro.REGENERATE, ro.ESCALATION]
    assert all(any(e["type"] == "routing" and "auto" in e for e in run) for run in events)

    # The report reads the task store read-only: "simple request" was routed twice, both followed by a signal
    from scripts.bench import profile_runs

    database = services.settings.paths.data_dir / "chat_history.sqlite3"
    assert sqlite3.connect(database).execute("SELECT count(*) FROM task_state WHERE part = 'routing'").fetchone()[0] == 5
    assert profile_runs.main(["--routing", "--data-dir", str(services.settings.paths.data_dir),
                              "--json", str(tmp_path / "routing.json")]) == 0
    report = capsys.readouterr().out
    assert "| simple request | 2 | 2 | 100% |" in report
    assert json.loads((tmp_path / "routing.json").read_text())["simple request"]["escalation"] == 2


def test_with_escalation_off_the_router_decides_alone(services, tmp_path):
    runner, fake, used = runner_with_router(services, tmp_path)
    services.settings.router.outcome_escalation = False
    firsts, parts, _ = play(services, runner, fake, used, [TURNS[0], TURNS[1], TURNS[4]])
    assert firsts == [FAST, FAST, FAST]                                     # the router's own choice every time
    assert all(not p["escalated"] for p in parts)
    assert parts[2]["signals"] == [ro.REGENERATE]                           # the signal is still recorded
