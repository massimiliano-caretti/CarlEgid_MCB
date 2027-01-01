"""
Tool-call reliability per model and machine (engine/llm/catalogue/tool_reliability.py; the model-reliability part of
the Agent Gate item):

  - the samples of a trace file: steps that offered tools only (no analyses, compactions or tool-less calls); a step
    whose calls were all invalid did not call; a backend parse error is one invalid call; other errors, unreadable
    lines and unreadable files are skipped;
  - the backfill runs ONCE from the existing traces (read only), is remembered in the store, later traces are not read;
  - None below agent.tool_reliability_min_calls, a rolling window of agent.tool_reliability_window steps;
  - preferred_run_model: the threshold, loaded models first, no eviction unless agent.run_model_may_evict, a model
    that fits alongside, ties in the candidates' order, a fixed model and the setting off give None;
  - the live hook of the agent loop (ChatRunner, scripted model): one sample per step with tools, nothing with
    agent.tool_call_telemetry off; the model card, GET /api/models/cards and the turn's classification line show it.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from engine.agents.strategy import strategy_budget
from engine.agents.tool_choice import tool_telemetry as tt
from engine.llm.catalogue import tool_reliability as tr

MACHINE = "test-machine"
LOCAL = ("127.0.0.1", 50000)


@pytest.fixture()
def machine(monkeypatch):
    monkeypatch.setattr("engine.llm.speeds.machine._MACHINE", [MACHINE])
    tr.forget_stores()
    yield MACHINE
    tr.forget_stores()


def _settings(tmp_path, **agent):
    defaults = {"tool_call_telemetry": True, "tool_reliability_window": 200, "tool_reliability_min_calls": 10,
                "run_model_by_reliability": True, "run_model_min_reliability": 0.6, "run_model_may_evict": False,
                "specialists": {}}
    defaults.update(agent)
    return SimpleNamespace(agent=SimpleNamespace(**defaults), paths=SimpleNamespace(data_dir=tmp_path))


def _services(tmp_path, **agent):
    return SimpleNamespace(settings=_settings(tmp_path, **agent))


def _seed(services, model, called, total, machine=MACHINE):
    store = tr.store_for(services)
    for index in range(total):
        store.record(model, machine, index < called)


def _call(model, calls=0, kind="step", tools=True, error=""):
    record = {"type": "call", "kind": kind, "model": model, "tools_hash": "abc123" if tools else tr._empty_tools_hash(),
              "tool_calls": [{"name": "read_file", "arguments": {}}] * calls}
    if error:
        record["error"] = error
    return record


def _telemetry(model, invalid):
    return {"type": "event", "kind": "tool_call_telemetry", "model": model, "invalid": invalid}


def _write_trace(path: Path, records):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(json.dumps(r) for r in records) + "\nnot json\n[]\n", encoding="utf-8")


# --------------------------------------------------------------------------- #
# The samples of a trace, the backfill
# --------------------------------------------------------------------------- #

def test_samples_from_a_synthetic_trace(tmp_path):
    path = tmp_path / "chat" / "20260101-000000_abc.jsonl"
    _write_trace(path, [
        {"type": "event", "kind": "think"},
        _call("m", calls=1),                                                     # called
        {"type": "tool", "name": "read_file", "ok": True},
        _call("m", calls=0),                                                     # the final answer: no call
        _call("m", calls=0, error="OllamaError: XML syntax error on line 3"),    # a parse error: one invalid call
        _call("m", calls=1),                                                     # the retry that worked
        _call("m", calls=0, error="RemoteProtocolError: Server disconnected"),   # not the model's doing: skipped
        _call("m", calls=2), _telemetry("m", 1),                                 # one of two calls invalid
        _call("m", calls=1), _telemetry("m", 1),                                 # its only call invalid: no call
        _call("m", calls=1), _telemetry("other", 1),                             # another model's event: ignored
        _call("m", calls=1, kind="analysis"),                                    # not a step
        _call("m", calls=0, kind="compaction"),
        _call("m", calls=0, tools=False),                                        # no tools offered
        _call("other", calls=1),
        {"type": "call", "kind": "step", "model": "", "tools_hash": "x"},         # no model
    ])
    assert tr.samples_from_trace(path) == [("m", 1, 0), ("m", 0, 0), ("m", 0, 1), ("m", 1, 0), ("m", 1, 1), ("m", 0, 1),
                                           ("m", 1, 0), ("other", 1, 0)]
    assert tr.samples_from_trace(tmp_path / "missing.jsonl") == []


def test_backfill_runs_once_and_keeps_the_latest_steps(tmp_path, machine):
    services = _services(tmp_path, tool_reliability_window=5, tool_reliability_min_calls=3)
    traces = tmp_path / "traces" / "chat1"
    _write_trace(traces / "20260101-000000_old.jsonl", [_call("m-a", calls=0)] * 5 + [_call("m-w", calls=0)] * 5)
    _write_trace(traces / "20260102-000000_new.jsonl", [_call("m-a", calls=1)] * 4 + [_call("m-w", calls=1)] * 5)
    (traces / "broken.jsonl").write_bytes(b"\xff\xfe not a trace")
    assert tr.tool_call_reliability("m-a", services) == 0.8              # the window keeps the 5 latest: 4 of 5
    assert tr.tool_call_reliability("m-w", services) == 1.0              # oldest first: the new trace wins
    stored = json.loads((tmp_path / tr.STATS_FILE).read_text(encoding="utf-8"))
    assert stored["backfill"]["files"] == 3 and stored["backfill"]["steps"] == 19 and stored["backfill"]["machine"] == MACHINE
    # Done once: a later trace is not read, and the store survives without the traces
    _write_trace(traces / "20260103-000000_later.jsonl", [_call("m-b", calls=1)] * 20)
    for file in traces.glob("2026010[12]*.jsonl"):
        file.unlink()
    tr.forget_stores()
    assert tr.tool_call_reliability("m-a", services) == 0.8
    assert tr.tool_call_reliability("m-b", services) is None
    rows = tr.table(services)
    assert [(row["model"], row["calls"], row["reliability"]) for row in rows] == [("m-a", 5, 0.8), ("m-w", 5, 1.0)]


def test_the_backfill_of_the_async_callers_runs_off_the_event_loop(tmp_path, machine, monkeypatch):
    """Review 2026-10-29: record_step / reliability_for parsed up to 2000 traces (and fsynced) on the event loop."""
    import threading

    services = _services(tmp_path)
    _write_trace(tmp_path / "traces" / "chat1" / "20260101-000000_a.jsonl", [_call("m", calls=1)] * 3)
    threads = []
    real = tr.samples_from_trace
    monkeypatch.setattr(tr, "samples_from_trace", lambda path: threads.append(threading.current_thread()) or real(path))
    asyncio.run(tr.record_step(services, "m", [(tt.NATIVE, "")], offered=True,
                               calls=[{"id": "c1", "name": "read_file", "arguments": {}}]))
    assert threads and threading.main_thread() not in threads
    assert tr.summary_for(services, "m")["calls"] == 4                       # 3 backfilled + the step
    tr.forget_stores()
    (tmp_path / tr.STATS_FILE).unlink()
    threads.clear()
    asyncio.run(tr.reliability_for(services, "m"))
    assert threads and threading.main_thread() not in threads


def test_none_below_min_calls_and_the_rolling_window(tmp_path, machine):
    services = _services(tmp_path, tool_reliability_min_calls=10)
    one_call = [{"id": "c1", "name": "read_file", "arguments": {}}]

    async def record(times, outcome):
        for _ in range(times):
            await tr.record_step(services, "m", [(outcome, "")], offered=True, calls=one_call)

    asyncio.run(record(9, tt.NATIVE))
    assert asyncio.run(tr.reliability_for(services, "m")) is None             # one step short
    assert tr.summary_for(services, "m")["calls"] == 9 and tr.summary_for(services, "m")["measured"] is False
    asyncio.run(record(1, tt.UNKNOWN_TOOL))
    assert asyncio.run(tr.reliability_for(services, "m")) == 0.9
    assert tr.summary_for(services, "m")["invalid"] == 1
    # Tools not offered, or the telemetry switch off: nothing recorded
    asyncio.run(tr.record_step(services, "m", [(tt.NATIVE, "")], offered=False, calls=one_call))
    services.settings.agent.tool_call_telemetry = False
    asyncio.run(record(3, tt.NATIVE))
    assert tr.summary_for(services, "m")["calls"] == 10
    services.settings.agent.tool_call_telemetry = True
    # A rolling window: the oldest steps leave
    services.settings.agent.tool_reliability_window = 4
    asyncio.run(record(4, tt.NATIVE))
    assert tr.summary_for(services, "m")["calls"] == 4
    services.settings.agent.tool_reliability_min_calls = 4
    assert tr.tool_call_reliability("m", services) == 1.0
    assert tr.tool_call_reliability("", services) is None and tr.tool_call_reliability("never", services) is None
    assert tr.store_for(services).latest_machine("m") == MACHINE


def test_step_sample_from_the_telemetry_outcomes():
    a, b = {"id": "a", "name": "x", "arguments": {}}, {"id": "b", "name": "y", "arguments": {}}
    assert tr.step_sample([(tt.NATIVE, "")], [a]) == (True, 0)
    assert tr.step_sample([(tt.UNKNOWN_TOOL, "x")], [a]) == (False, 1)
    assert tr.step_sample([(tt.UNNAMED, ""), (tt.SCHEMA, "missing:path"), (tt.NATIVE, "")], [a, b]) == (True, 2)
    assert tr.step_sample([(tt.INVALID_JSON, "")], [a], recovered={"a"}) == (True, 0)   # fixed by the recovery
    assert tr.step_sample([(tt.BACKEND_PARSE_ERROR, "")], None) == (False, 1)
    assert tr.step_sample([], []) == (False, 0)


def test_settings_defaults():
    from engine.core.settings import AgentSettings

    defaults = AgentSettings()
    assert (defaults.tool_reliability_window, defaults.tool_reliability_min_calls) == (200, 10)
    assert (defaults.run_model_by_reliability, defaults.run_model_min_reliability, defaults.run_model_may_evict,
            defaults.delegation_step_thinking) == (False, 0.6, False, False)
    assert tr.window_size(SimpleNamespace(agent=SimpleNamespace(tool_reliability_window="x"))) == tr.DEFAULT_WINDOW
    assert tr.min_calls(SimpleNamespace(agent=SimpleNamespace(tool_reliability_min_calls=0))) == tr.DEFAULT_MIN_CALLS


# --------------------------------------------------------------------------- #
# preferred_run_model
# --------------------------------------------------------------------------- #

def test_preferred_run_model_rules(tmp_path, machine):
    services = _services(tmp_path)
    _seed(services, "a", 9, 10)              # 0.9, not loaded
    _seed(services, "b", 8, 10)              # 0.8, loaded
    _seed(services, "c", 5, 10)              # 0.5, the chat's model (loaded)
    _seed(services, "d", 3, 3)               # too few steps
    candidates = ["a", "b", "c", "d"]
    agent = services.settings.agent
    # Loaded first: b; a would evict the chat's model
    assert tr.preferred_run_model("physics", candidates, loaded=["b"], chat_model="c", services=services) == "b"
    assert tr.preferred_run_model("physics", ["a", "c"], chat_model="c", services=services) is None
    assert tr.preferred_run_model("physics", ["a", "c"], fits=["a"], chat_model="c", services=services) == "a"
    agent.run_model_may_evict = True
    assert tr.preferred_run_model("physics", ["a", "c"], chat_model="c", services=services) == "a"
    assert tr.preferred_run_model("physics", candidates, loaded=["b"], chat_model="c", services=services) == "b"
    agent.run_model_may_evict = False
    # The threshold
    agent.run_model_min_reliability = 0.85
    assert tr.preferred_run_model("physics", candidates, loaded=["b"], chat_model="c", services=services) is None
    agent.run_model_min_reliability = 0.6
    # Ties keep the candidates' order; the highest reliability wins within a tier
    _seed(services, "e", 8, 10)
    assert tr.preferred_run_model("physics", ["e", "b"], loaded=["b", "e"], services=services) == "e"
    assert tr.preferred_run_model("physics", ["c", "b"], loaded=["b", "c"], services=services) == "b"
    assert tr.preferred_run_model("physics", [], loaded=["b"], services=services) is None
    # A fixed model (the owner's setting), an agent object, the setting off
    agent.specialists = {"physics": {"model": "x"}}
    assert tr.preferred_run_model(SimpleNamespace(name="physics"), candidates, loaded=["b"], services=services) is None
    assert tr.preferred_run_model("chemistry", candidates, loaded=["b"], services=services) == "b"
    agent.specialists = {}
    agent.run_model_by_reliability = False
    assert tr.preferred_run_model("physics", candidates, loaded=["b"], services=services) is None


# --------------------------------------------------------------------------- #
# Through the agent loop, the model card, the route and the classification line
# --------------------------------------------------------------------------- #

def _two_step_turn(services, tmp_path, name):
    from engine.agents.chat.request import ChatTurnRequest
    from tests.unit.agents.strategy.test_requirements_attempts import drain
    from tests.unit.agents.chat.test_workflow_examples import MODEL, call, make_project, runner_with_small_model

    project = make_project(tmp_path / name)
    runner, fake, _ = runner_with_small_model(services, project, enabled=False)

    async def scenario():
        conversation = services.conversations.create_conversation(model=MODEL)
        services.conversations.update_conversation(conversation["id"], code_folder=str(project))
        services.permissions.set_full_access(conversation["id"], True)
        fake.scripts = [call("read_file", path="calc.py"), {"message": {"content": "calc.py defines average."}, "done": True}]
        await drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation["id"], message="Look at calc.py",
                                                       model=MODEL, language="en")))
        await asyncio.gather(*runner._background, return_exceptions=True)
        return await strategy_budget.current_machine(services)

    return asyncio.run(scenario())


def test_live_hook_records_one_sample_per_step_with_tools(services, tmp_path):
    from tests.unit.agents.chat.test_workflow_examples import MODEL

    tr.forget_stores()
    machine = _two_step_turn(services, tmp_path, "on")
    summary = tr.store_for(services).summary(MODEL, machine)
    assert (summary["calls"], summary["called"], summary["invalid"]) == (2, 1, 0)   # the read, then the final answer
    assert (services.settings.paths.data_dir / tr.STATS_FILE).is_file()
    services.settings.agent.tool_call_telemetry = False
    _two_step_turn(services, tmp_path, "off")
    assert tr.store_for(services).summary(MODEL, machine)["calls"] == 2             # nothing more recorded


def test_card_route_and_classification_line(services):
    from engine.agents.strategy import turn_classification as tc
    from engine.llm.catalogue import model_card as mc

    tr.forget_stores()
    machine = asyncio.run(strategy_budget.current_machine(services))
    _seed(services, "m-card", 10, 12, machine)
    card = asyncio.run(mc.build_card(services, "m-card"))
    section = card["tool_reliability"]
    assert (section["calls"], section["called"], section["reliability"], section["measured"]) == (12, 10, round(10 / 12, 4), True)
    assert section["min_calls"] == 10 and section["machine"] == machine
    empty = asyncio.run(mc.build_card(services, "never-seen"))["tool_reliability"]
    assert empty["calls"] == 0 and empty["reliability"] is None and empty["measured"] is False

    record = tc.begin("normal", None, {"model": "m-card", "reason": "chosen"}, False)
    tc.finish(record, services=services)
    assert record.log_line().endswith("; tool-reliability 0.83") and record.to_dict()["tool_reliability"] == round(10 / 12, 4)
    plain = tc.begin("normal", None, {"model": "m-card", "reason": "chosen"}, False)
    tc.finish(plain)                                                             # no services: the line as before
    assert "tool-reliability" not in plain.log_line() and plain.tool_reliability is None
    unknown = tc.begin("normal", None, {"model": "never-seen", "reason": "chosen"}, False)
    tc.finish(unknown, services=services)
    assert "tool-reliability" not in unknown.log_line()


def test_cards_route_carries_the_reliability(isolated_settings):
    from engine.llm.catalogue.model_registry import ModelInfo
    from engine.main import create_app

    application = create_app()
    with TestClient(application, client=LOCAL) as api:
        services = application.state.services
        tr.forget_stores()
        tt.forget_stores()
        models = {"m-tools": ModelInfo(name="m-tools", capabilities=["tools"]), "m-chat": ModelInfo(name="m-chat")}

        async def get(name):
            return models.get(name)

        async def list_models():
            return list(models.values())

        services.models.get = get
        services.models.list_models = list_models
        machine = asyncio.run(strategy_budget.current_machine(services))
        _seed(services, "m-tools", 7, 10, machine)
        cards = api.get("/api/models/cards").json()
        assert set(cards) == {"m-tools"} and cards["m-tools"]["tool_reliability"] == 0.7 and cards["m-tools"]["weak"] is False
        card = api.get("/api/models/card?name=m-tools").json()
        assert card["tool_reliability"]["reliability"] == 0.7
