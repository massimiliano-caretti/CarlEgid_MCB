"""
Constrained recovery of invalid tool calls (To-do list 3, X1: engine/agents/loop/constrained_recovery.py), an experiment:

  - on only when the request asks for it (bench A/B) or the model is listed; off by default;
  - only calls with unusable arguments are asked again, once, with the tool's JSON schema as the answer format;
    valid recovered arguments replace the invalid ones, anything else leaves the call as it was;
  - the telemetry keeps measuring what the model wrote (invalid_json), each recovery leaves an event in the run;
  - MULTI-TURN through the real ChatRunner: with the recovery on, the tool runs with the recovered arguments and the
    next turn sends them back to the model; off (default or explicit), the model's requests are the same as before;
  - scripts/bench/constrained_recovery_ab.py: the verdict per model from two bench runs, and the refusal of mixed arms.
"""

from __future__ import annotations

import asyncio
import json
import re

import pytest

from engine.agents.loop import constrained_recovery as cr
from engine.agents.tool_choice import tool_telemetry as tt
from engine.agents.loop.tool_call_repair import INVALID_ARGUMENTS_KEY

READ_SCHEMA = {"type": "object", "properties": {"path": {"type": "string"}, "limit": {"type": "integer"}},
               "required": ["path"]}


def test_wanted_by_request_or_listed_model():
    from types import SimpleNamespace

    settings = SimpleNamespace(agent=SimpleNamespace(constrained_recovery_models=["m-listed"]))
    assert cr.wanted(settings, "m-listed") is True and cr.wanted(settings, "m-other") is False
    assert cr.wanted(settings, "m-other", True) is True and cr.wanted(settings, "m-listed", False) is False
    assert cr.wanted(SimpleNamespace(agent=SimpleNamespace()), "m") is False                  # default: off


@pytest.mark.parametrize("arguments, problem", [
    ({"path": "a.py"}, None),
    ({INVALID_ARGUMENTS_KEY: "{path: a.py"}, "malformed JSON"),
    ({}, "missing:path"),
    ({"path": "a.py", "limit": "ten"}, "type:limit"),
])
def test_problem_of(arguments, problem):
    assert cr.problem_of({"name": "read_file", "arguments": arguments}, READ_SCHEMA) == problem


def test_schema_and_answer_checks():
    assert cr.usable_schema(READ_SCHEMA) and not cr.usable_schema({"type": "object", "properties": {}})
    assert not cr.usable_schema(None) and not cr.usable_schema({"type": "string"})
    assert cr.parse_recovered('{"path": "a.py"}', READ_SCHEMA) == {"path": "a.py"}
    assert cr.parse_recovered('{"limit": 3}', READ_SCHEMA) is None                            # still missing path
    assert cr.parse_recovered("not json", READ_SCHEMA) is None and cr.parse_recovered("[1]", READ_SCHEMA) is None


def test_recover_call_sends_the_schema_and_never_raises():
    seen = {}

    async def chat(model, messages, think=None, options=None, format=None):
        seen.update(model=model, messages=messages, think=think, options=options, format=format)
        return {"content": '{"path": "calc.py"}'}

    async def broken(*args, **kwargs):
        raise RuntimeError("backend down")

    call = {"name": "read_file", "arguments": {INVALID_ARGUMENTS_KEY: "{path"}}
    history = [{"role": "user", "content": "read calc.py"}]
    arguments = asyncio.run(cr.recover_call(chat, "m", history, "", call, READ_SCHEMA, "malformed JSON", {"num_ctx": 8192}))
    assert arguments == {"path": "calc.py"} and seen["format"] == READ_SCHEMA and seen["think"] is False
    assert seen["options"]["num_ctx"] == 8192 and seen["options"]["temperature"] == 0         # same window: no reload
    assert seen["messages"][:1] == history and "read_file" in seen["messages"][-1]["content"]
    assert asyncio.run(cr.recover_call(broken, "m", history, "", call, READ_SCHEMA, "x", None)) is None


# --------------------------------------------------------------------------- #
# Multi-turn through the ChatRunner
# --------------------------------------------------------------------------- #

def raw_call(name, arguments):
    return {"message": {"content": "", "tool_calls": [{"function": {"name": name, "arguments": arguments}}]}, "done": True}


def run_two_turns(services, tmp_path, name, override=None):
    from engine.agents.chat.runner import ChatTurnRequest
    from tests.unit.agents.strategy.test_requirements_attempts import drain
    from tests.unit.agents.chat.test_workflow_examples import MODEL, make_project, runner_with_small_model

    (services.settings.paths.data_dir / tt.STATS_FILE).unlink(missing_ok=True)
    tt.forget_stores()
    project = make_project(tmp_path / name)
    runner, fake, _ = runner_with_small_model(services, project, enabled=False)
    recoveries = []

    async def chat(model, messages, tools=None, think=None, options=None, format=None, **kwargs):
        if format is not None:
            recoveries.append({"model": model, "format": format, "note": messages[-1]["content"]})
            return {"content": '{"path": "calc.py"}'}
        return {"content": ""}

    services.ollama.chat = chat

    async def scenario():
        conversation = services.conversations.create_conversation(model=MODEL)
        services.conversations.update_conversation(conversation["id"], code_folder=str(project))
        services.permissions.set_full_access(conversation["id"], True)
        fake.scripts = [raw_call("read_file", "{path: calc.py"), {"message": {"content": "Read it."}, "done": True}]
        await drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation["id"], message="Look at calc.py",
                                                       model=MODEL, language="en", constrained_recovery=override)))
        fake.scripts = [{"message": {"content": "Nothing else."}, "done": True}]
        await drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation["id"], message="Anything else?",
                                                       model=MODEL, language="en", constrained_recovery=override)))
        await asyncio.gather(*runner._background, return_exceptions=True)
        return conversation

    conversation = asyncio.run(scenario())
    events = [e for run in runner.task_store.runs(conversation["id"]) for e in runner.task_store.events(run["id"])
              if e["kind"] == "decision" and e.get("type") in ("constrained_recovery", "tool_call_telemetry")]
    outcomes = [e for e in tt.store_for(services).all_entries() if e["model"] == MODEL]
    return list(fake.calls), recoveries, events, outcomes


def tool_results(calls):
    return [m for call in calls for m in call if m.get("role") == "tool"]


def test_two_turns_recovered_arguments_run_the_tool_and_stay_in_the_chat(services, tmp_path):
    calls, recoveries, events, outcomes = run_two_turns(services, tmp_path, "on", override=True)
    schema = services.tools.get("read_file").input_schema
    assert len(recoveries) == 1 and recoveries[0]["format"] == schema and "malformed JSON" in recoveries[0]["note"]
    results = tool_results(calls[1:2])
    assert results and "def average" in results[-1]["content"]                   # the tool ran on calc.py
    # The next turn sends the recovered call back to the model, as {path: calc.py}
    sent = [tc for m in calls[-1] for tc in (m.get("tool_calls") or [])]
    assert any((tc.get("function") or tc).get("arguments") in ({"path": "calc.py"}, '{"path": "calc.py"}') for tc in sent)
    recovery = [e for e in events if e["type"] == "constrained_recovery"]
    assert len(recovery) == 1 and recovery[0]["recovered"] is True and recovery[0]["tool"] == "read_file"
    assert outcomes[0]["outcomes"] == {"invalid_json": 1}                          # telemetry: what the model wrote


def normalised(calls, name):
    def text(message):
        return re.sub(r"workspace/[0-9a-f]{32}", "workspace/ID", json.dumps(message, sort_keys=True)).replace(f"/{name}/proj", "/proj")
    return [[text(m) for m in call] for call in calls]


def test_off_by_default_and_explicit_off_change_nothing(services, tmp_path):
    default_calls, default_recoveries, default_events, _ = run_two_turns(services, tmp_path, "default")
    off_calls, off_recoveries, _, off_outcomes = run_two_turns(services, tmp_path, "off", override=False)
    assert default_recoveries == [] and off_recoveries == []
    assert not [e for e in default_events if e["type"] == "constrained_recovery"]
    results = tool_results(default_calls[1:2])
    assert results and "invalid arguments" in results[-1]["content"]              # the model reads the error, as before
    assert normalised(default_calls, "default") == normalised(off_calls, "off")
    assert off_outcomes[0]["outcomes"] == {"invalid_json": 1}


def test_listed_model_is_recovered_without_the_request_flag(services, tmp_path):
    from tests.unit.agents.chat.test_workflow_examples import MODEL

    services.settings.agent.constrained_recovery_models = [MODEL]
    _, recoveries, _, _ = run_two_turns(services, tmp_path, "listed")
    assert len(recoveries) == 1


# --------------------------------------------------------------------------- #
# The A/B verdict
# --------------------------------------------------------------------------- #

def bench_rows(label, arm, model, passed, invalid, recovered=0, attempts=0, tasks=4):
    return [{"label": label, "run": f"{label}-1", "task": f"t{i}", "model": "auto", "resolved_model": model,
             "passed": passed[i], "invalid_calls": invalid[i], "recovered_calls": recovered if i == 0 else 0,
             "recovery_attempts": attempts if i == 0 else 0, "constrained_recovery": arm} for i in range(tasks)]


def test_ab_verdict_per_model(tmp_path, capsys):
    from scripts.bench import constrained_recovery_ab as ab

    off = (bench_rows("x1-off", False, "m-a", [True, False, True, True], [2, 3, 0, 1])
           + bench_rows("x1-off", False, "m-b", [True, True, True, True], [0, 0, 0, 0])
           + bench_rows("x1-off", False, "m-c", [True, True, True, False], [1, 1, 0, 0]))
    on = (bench_rows("x1-on", True, "m-a", [True, True, True, True], [2, 3, 0, 1], recovered=5, attempts=6)
          + bench_rows("x1-on", True, "m-b", [True, True, True, True], [0, 0, 0, 0])
          + bench_rows("x1-on", True, "m-c", [True, False, False, False], [1, 1, 0, 0], recovered=2, attempts=2))
    table = ab.compare(ab.latest_run(off, "x1-off"), ab.latest_run(on, "x1-on"))
    assert table["m-a"]["verdict"] == "enable" and table["m-a"]["invalid_off"] == 6 and table["m-a"]["invalid_on"] == 1
    assert table["m-b"]["reason"] == "no invalid tool calls to recover"
    assert table["m-c"]["verdict"] == "keep off" and table["m-c"]["reason"] == "pass rate dropped"

    (tmp_path / "results.jsonl").write_text("".join(json.dumps(r) + "\n" for r in off + on), encoding="utf-8")
    assert ab.main(["--off", "x1-off", "--on", "x1-on", "--results-dir", str(tmp_path)]) == 0
    assert 'constrained_recovery_models: ["m-a"]' in capsys.readouterr().out
    # A run made without the A/B flag is refused
    mixed = [dict(r, constrained_recovery=None) for r in on]
    (tmp_path / "results.jsonl").write_text("".join(json.dumps(r) + "\n" for r in off + mixed), encoding="utf-8")
    assert ab.main(["--off", "x1-off", "--on", "x1-on", "--results-dir", str(tmp_path)]) == 2
