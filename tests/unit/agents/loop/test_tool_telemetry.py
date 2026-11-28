"""
Tool-call telemetry per model (To-do list 3, M2: engine/agents/tool_choice/tool_telemetry.py):

  - how the arguments of a call were read and which text format a recovered call used (tool_call_repair.py), with
    the existing results unchanged;
  - one outcome per call, in a fixed priority (unknown tool > invalid JSON > schema > repaired > native);
  - counts per model AND machine, persisted, rates only above MIN_SAMPLES, least recently used entries dropped;
  - MULTI-TURN through the real ChatRunner with a scripted model: a repaired JSON, an unknown tool, a missing
    argument, a call written in the text, an unreadable JSON are each counted once; the run carries the
    "tool_call_telemetry" events; the calls sent back to the model keep exactly {id, name, arguments} (measuring
    only: no prompt changes); agent.tool_call_telemetry = false records nothing;
  - scripts/bench/profile_runs.py summarises the outcomes per model.
"""

from __future__ import annotations

import asyncio
import json

import pytest

from engine.agents.tool_choice import tool_telemetry as tt
from engine.agents.loop.tool_call_repair import (ARGS_EMPTY, ARGS_INVALID, ARGS_JSON, ARGS_LITERAL, ARGS_OBJECT,
                                            ARGS_TRAILING_COMMA, INVALID_ARGUMENTS_KEY, parse_arguments,
                                            parse_arguments_detail, parse_text_tool_calls)

READ_SCHEMA = {"type": "object", "properties": {"path": {"type": "string"}, "limit": {"type": "integer"},
                                                "mode": {"type": "string", "enum": ["text", "bytes"]}},
               "required": ["path"]}


# --------------------------------------------------------------------------- #
# Reading the calls (unchanged results, the extra detail on the side)
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("raw, step", [
    ({"path": "a"}, ARGS_OBJECT), (None, ARGS_EMPTY), ("  ", ARGS_EMPTY), ('{"path": "a"}', ARGS_JSON),
    ('{"path": "a",}', ARGS_TRAILING_COMMA), ("{'path': 'a', 'x': True}", ARGS_LITERAL), ("{nope", ARGS_INVALID),
    ("[1, 2]", ARGS_INVALID), (42, ARGS_INVALID),
])
def test_arguments_detail_names_the_reading_step(raw, step):
    arguments, found = parse_arguments_detail(raw)
    assert found == step
    assert arguments == parse_arguments(raw)                          # parse_arguments keeps its result
    assert (INVALID_ARGUMENTS_KEY in arguments) == (step == ARGS_INVALID)


def test_text_calls_report_their_format_without_changing_the_calls():
    tools = {"read_file", "run_tests"}
    cases = [
        ('<tool_call>{"name": "read_file", "arguments": {"path": "a.py"}}</tool_call>', ["tool_call_tag"]),
        ("<function=read_file><parameter=path>a.py</parameter></function>", ["xml_function"]),
        ('{"name": "run_tests", "arguments": {}}', ["json_parameters"]),   # a family format re-reads a bare answer
        ('<|python_tag|>{"name": "read_file", "parameters": {"path": "a.py"}}', ["python_tag"]),
    ]
    for content, expected in cases:
        report: list[str] = []
        calls, _ = parse_text_tool_calls(content, tools, {"read_file": READ_SCHEMA}, ("python_tag", "json_parameters"), report=report)
        plain, _ = parse_text_tool_calls(content, tools, {"read_file": READ_SCHEMA}, ("python_tag", "json_parameters"))
        assert report == expected and calls == plain and all(set(call) == {"name", "arguments"} for call in calls)
    report = []
    parse_text_tool_calls('{"name": "run_tests", "arguments": {}}', tools, report=report)    # no family formats
    assert report == ["bare_json"]
    report = []
    assert parse_text_tool_calls("just an answer", tools, report=report) == ([], "just an answer") and report == []


# --------------------------------------------------------------------------- #
# Classification
# --------------------------------------------------------------------------- #

def test_schema_problems_cover_required_types_and_enums():
    assert tt.schema_problems({"path": "a"}, READ_SCHEMA) == []
    assert tt.schema_problems({}, READ_SCHEMA) == ["missing:path"]
    assert tt.schema_problems({"path": 3, "limit": "10"}, READ_SCHEMA) == ["type:path", "type:limit"]
    assert tt.schema_problems({"path": "a", "limit": True}, READ_SCHEMA) == ["type:limit"]     # a bool is no integer
    assert tt.schema_problems({"path": "a", "mode": "xml"}, READ_SCHEMA) == ["enum:mode"]
    assert tt.schema_problems({"path": "a", "extra": 1}, READ_SCHEMA) == []                  # tools ignore extras
    assert tt.schema_problems({"path": None}, READ_SCHEMA) == []                             # null: the tool decides
    assert tt.schema_problems({"x": 1}, {"type": "object", "properties": {"x": {"type": ["integer", "string"]}}}) == []
    assert tt.schema_problems({"x": 1}, None) == []


def test_one_outcome_per_call_in_priority_order():
    tools = {"read_file": object()}
    assert tt.classify_call("rm_rf", {}, ARGS_JSON, tools, None) == (tt.UNKNOWN_TOOL, "rm_rf")
    assert tt.classify_call("read_file", {INVALID_ARGUMENTS_KEY: "x"}, ARGS_INVALID, tools, READ_SCHEMA)[0] == tt.INVALID_JSON
    assert tt.classify_call("read_file", {}, ARGS_TRAILING_COMMA, tools, READ_SCHEMA) == (tt.SCHEMA, "missing:path")
    assert tt.classify_call("read_file", {"path": "a"}, None, tools, READ_SCHEMA, "xml_function") == (tt.TEXT_FORMAT, "xml_function")
    assert tt.classify_call("read_file", {"path": "a"}, ARGS_LITERAL, tools, READ_SCHEMA) == (tt.REPAIRED_ARGUMENTS, ARGS_LITERAL)
    assert tt.classify_call("read_file", {"path": "a"}, ARGS_JSON, tools, READ_SCHEMA) == (tt.NATIVE, "")
    assert tt.rates({"native": 6, "text_format": 2, "schema": 1, "unknown_tool": 1}) == {
        "calls": 10, "native": 0.6, "repaired": 0.2, "invalid": 0.2}
    assert tt.rates({}) == {"calls": 0, "native": 0.0, "repaired": 0.0, "invalid": 0.0}


# --------------------------------------------------------------------------- #
# Persistent counts
# --------------------------------------------------------------------------- #

def test_counts_per_model_and_machine_persist_and_need_enough_samples(tmp_path, monkeypatch):
    path = tmp_path / tt.STATS_FILE
    store = tt.TelemetryStore(path)
    store.record("qwen", "machine-a", [(tt.NATIVE, "")] * 20 + [(tt.TEXT_FORMAT, "xml_function")] * 5 + [(tt.SCHEMA, "missing:path")] * 5)
    store.record("qwen", "machine-b", [(tt.UNKNOWN_TOOL, "x")])
    assert store.validity("qwen", "machine-a", min_samples=31) is None                  # 30 calls: not enough yet
    measured = store.validity("qwen", "machine-a", min_samples=30)
    assert measured["calls"] == 30 and measured["native"] == round(20 / 30, 4) and measured["formats"] == {"xml_function": 5}
    assert store.validity("qwen", "machine-b", min_samples=1)["invalid"] == 1.0         # another machine, apart
    store.save(force=True)
    again = tt.TelemetryStore(path)
    assert again.entry("qwen", "machine-a")["outcomes"] == {"native": 20, "text_format": 5, "schema": 5}
    monkeypatch.setattr("engine.llm.catalogue.tool_telemetry.MAX_ENTRIES", 2)   # defined there (moved down)
    again.record("third", "machine-a", [(tt.NATIVE, "")])
    assert len(again.all_entries()) == 2 and again.entry("qwen", "machine-a") == {}      # the least recently used dropped
    path.write_text("not json", encoding="utf-8")
    assert tt.TelemetryStore(path).all_entries() == []                                 # a broken file starts again


# --------------------------------------------------------------------------- #
# Multi-turn through the real ChatRunner
# --------------------------------------------------------------------------- #

def raw_call(name, arguments):
    """A native call whose arguments are the RAW text the model wrote (a JSON string, maybe broken)."""
    return {"message": {"content": "", "tool_calls": [{"function": {"name": name, "arguments": arguments}}]}, "done": True}


def test_two_turns_count_each_call_once_and_leave_the_prompts_alone(services, tmp_path):
    from engine.agents.chat.runner import ChatTurnRequest
    from engine.agents.strategy.strategy_budget import machine_key
    from tests.unit.agents.strategy.test_requirements_attempts import drain
    from tests.unit.agents.chat.test_workflow_examples import MODEL, make_project, runner_with_small_model

    tt.forget_stores()
    project = make_project(tmp_path)
    runner, fake, _ = runner_with_small_model(services, project, enabled=False)

    async def scenario():
        conversation = services.conversations.create_conversation(model=MODEL)
        services.conversations.update_conversation(conversation["id"], code_folder=str(project))
        services.permissions.set_full_access(conversation["id"], True)
        fake.scripts = [raw_call("read_file", '{"path": "calc.py",}'),              # repaired JSON
                        raw_call("delete_everything", '{"path": "x"}'),             # unknown tool
                        raw_call("read_file", "{}"),                                # missing "path"
                        {"message": {"content": "Read it."}, "done": True}]
        await drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation["id"], message="Look at calc.py",
                                                        model=MODEL, language="en")))
        fake.scripts = [{"message": {"content": '<tool_call>{"name": "read_file", "arguments": {"path": "calc.py"}}</tool_call>'},
                         "done": True},                                              # a call written in the text
                        raw_call("read_file", "{path: calc.py"),                     # unreadable JSON
                        {"message": {"content": "Done."}, "done": True}]
        await drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation["id"], message="Read it again",
                                                       model=MODEL, language="en")))
        await asyncio.gather(*runner._background, return_exceptions=True)
        return conversation

    conversation = asyncio.run(scenario())
    entries = [e for e in tt.store_for(services).all_entries() if e["model"] == MODEL]
    assert len(entries) == 1
    assert entries[0]["outcomes"] == {"repaired_arguments": 1, "unknown_tool": 1, "schema": 1, "text_format": 1, "invalid_json": 1}
    assert entries[0]["formats"] == {"tool_call_tag": 1}
    assert entries[0]["machine"].startswith("cpu") and entries[0]["machine"].split("-gpu")[0] == machine_key().split("-gpu")[0]
    stored = json.loads((services.settings.paths.data_dir / tt.STATS_FILE).read_text(encoding="utf-8"))
    assert next(iter(stored.values()))["outcomes"]["unknown_tool"] == 1                  # flushed at the end of the turn

    # The Run page of each turn carries the telemetry events
    runs = runner.task_store.runs(conversation["id"]) if hasattr(runner.task_store, "runs") else []
    run_ids = [run["id"] for run in runs] or [runner.task_store.latest_run(conversation["id"])["id"]]
    events = [e for run_id in run_ids for e in runner.task_store.events(run_id)
              if e["kind"] == "decision" and e.get("type") == "tool_call_telemetry"]
    assert events and any("unknown_tool:1" in e.get("outcomes", []) for e in events)
    assert all(e.get("model") == MODEL for e in events)

    # Measuring only: every call stored in the chat (and sent back to the model) is exactly {id, name, arguments}
    for message in services.conversations.list_messages(conversation["id"]):
        for stored_call in message.get("tool_calls") or []:
            assert set(stored_call) <= {"id", "name", "arguments"}, stored_call
    for request in fake.calls:
        assert "telemetry" not in json.dumps(request).lower()


def test_telemetry_off_records_nothing(services, tmp_path):
    from engine.agents.chat.runner import ChatTurnRequest
    from tests.unit.agents.strategy.test_requirements_attempts import drain
    from tests.unit.agents.chat.test_workflow_examples import MODEL, make_project, runner_with_small_model

    tt.forget_stores()
    project = make_project(tmp_path)
    runner, fake, _ = runner_with_small_model(services, project, enabled=False)
    services.settings.agent.tool_call_telemetry = False

    async def scenario():
        conversation = services.conversations.create_conversation(model=MODEL)
        fake.scripts = [raw_call("delete_everything", "{}"), {"message": {"content": "ok"}, "done": True}]
        await drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation["id"], message="hi", model=MODEL, language="en")))

    asyncio.run(scenario())
    assert tt.store_for(services).all_entries() == []
    assert not (services.settings.paths.data_dir / tt.STATS_FILE).exists()


def test_profile_report_summarises_the_outcomes_per_model():
    import importlib
    import sys
    from pathlib import Path

    from tests.support.script_folders import add_script_folders
    add_script_folders("bench")
    profiler = importlib.import_module("profile_runs")
    turn = profiler.Turn(name="t1", events=[], timeline=[
        {"kind": "decision", "type": "tool_call_telemetry", "model": "qwen", "outcomes": ["native:3", "schema:1"]},
        {"kind": "decision", "type": "tool_call_telemetry", "model": "qwen", "outcomes": ["native:1"]},
    ], traces=[], meta={"model": "qwen"})
    assert profiler.tool_call_telemetry(turn) == {"qwen": {"native": 4, "schema": 1}}
    profile = profiler.profile_turn(turn)
    report = profiler.format_report([profile], "Profile", 5)
    assert "## Tool calls per model" in report and "| qwen | 5 | 80% | 0% | 20% |" in report
    assert profiler.profile_json([profile])["total"]["telemetry"] == {"qwen": {"native": 4, "schema": 1}}
