"""
Measured model card (To-do list 3, M3: engine/llm/catalogue/model_card.py):

  - judge(): weak only with enough calls AND an invalid share >= WEAK_INVALID or repaired + invalid >= WEAK_NOT_NATIVE;
  - build_card(): every section from its own store (tool calls per model and machine, edits, speeds, coding benchmark
    with "auto" runs resolved to the real model, latest eval); a missing source is an empty section, never an error;
  - GET /api/models/card and /api/models/cards (the model menu);
  - MULTI-TURN through the real ChatRunner: a model measured weak gets the tool-use examples, every family repair
    format (a tool_code call in the text is executed) and a "measured_model" decision in its run, in every turn;
    the same model unmeasured, or measured fine, gets the prompt it had before (byte-identical system prompt).
"""

from __future__ import annotations

import asyncio
import json
import re

import pytest
from fastapi.testclient import TestClient

from engine.agents.tool_choice import tool_telemetry as tt
from engine.llm.catalogue import model_card as mc

LOCAL = ("127.0.0.1", 50000)


@pytest.mark.parametrize("validity, weak, reasons", [
    (None, False, 0),                                                          # not measured: never weak
    ({"calls": 40, "native": 0.9, "repaired": 0.05, "invalid": 0.05}, False, 0),
    ({"calls": 40, "native": 0.8, "repaired": 0.0, "invalid": 0.2}, True, 1),   # invalid >= 15%
    ({"calls": 40, "native": 0.6, "repaired": 0.3, "invalid": 0.1}, True, 1),   # repaired + invalid >= 30%
    ({"calls": 40, "native": 0.5, "repaired": 0.2, "invalid": 0.3}, True, 2),
])
def test_judge_uses_relative_thresholds_only_once_measured(validity, weak, reasons):
    profile = mc.judge(validity)
    assert profile.weak is weak and len(profile.reasons) == reasons
    assert profile.measured is (validity is not None)
    assert set(profile.as_dict()) == {"weak", "measured", "calls", "invalid", "repaired", "reasons"}


def seed(services, model, outcomes):
    from engine.agents.strategy.strategy_budget import current_machine

    machine = asyncio.run(current_machine(services))
    tt.store_for(services).record(model, machine, outcomes)
    return machine


def test_measured_weak_needs_min_samples_and_the_setting(services):
    tt.forget_stores()
    seed(services, "m-weak", [(tt.INVALID_JSON, "")] * (tt.MIN_SAMPLES - 1))
    assert asyncio.run(mc.measured_weak(services, "m-weak")).weak is False             # one call short
    seed(services, "m-weak", [(tt.INVALID_JSON, "")])
    assert asyncio.run(mc.measured_weak(services, "m-weak")).weak is True
    services.settings.agent.tool_call_telemetry = False
    assert asyncio.run(mc.measured_weak(services, "m-weak")).weak is False             # off: as before
    services.settings.agent.tool_call_telemetry = True
    assert asyncio.run(mc.measured_weak(services, "never-seen")).as_dict()["measured"] is False


def test_card_sections_come_from_their_stores(services):
    tt.forget_stores()
    machine = seed(services, "m-card", [(tt.NATIVE, "")] * 20 + [(tt.TEXT_FORMAT, "tool_call_tag")] * 10 + [(tt.SCHEMA, "missing:path")] * 5)
    data_dir = services.settings.paths.data_dir
    (data_dir / "bench").mkdir(parents=True, exist_ok=True)
    rows = [
        {"run": "r1", "model": "auto", "resolved_model": "m-card", "passed": True, "category": "v1"},
        {"run": "r2", "model": "auto", "resolved_model": "m-card", "passed": True, "category": "v1", "label": "latest"},
        {"run": "r2", "model": "auto", "resolved_model": "m-card", "passed": False, "category": "v2"},
        {"run": "r2", "model": "auto", "resolved_model": "m-card", "skipped": True, "passed": False},
        {"run": "r3", "model": "other", "passed": True},
    ]
    (data_dir / "bench" / "results.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\nnot json\n", encoding="utf-8")
    (data_dir / "eval").mkdir(parents=True, exist_ok=True)
    (data_dir / "eval" / "eval_20260101.json").write_text(json.dumps({"started": "old", "summary": [{"model": "m-card", "total": 4, "passed": 1}]}))
    (data_dir / "eval" / "eval_20260201.json").write_text(json.dumps({"started": "new", "summary": [
        {"model": "m-card", "total": 5, "passed": 4}, {"model": "m-card", "total": 5, "passed": 5}, {"model": "x", "total": 1, "passed": 0}]}))

    card = asyncio.run(mc.build_card(services, "m-card"))
    assert card["model"] == "m-card" and card["machine"] == machine
    calls = card["tool_calls"]
    assert calls["calls"] == 35 and calls["measured"] is True and calls["formats"] == {"tool_call_tag": 10}
    assert calls["invalid"] == round(5 / 35, 4) and calls["repaired"] == round(10 / 35, 4)
    assert card["profile"]["weak"] is True and card["profile"]["measured"] is True       # 15 / 35 = 43% not native
    assert card["coding_bench"] == {"run": "r2", "label": "latest", "tasks": 2, "pass_rate": 0.5,
                                    "by_category": {"v1": 1.0, "v2": 0.0}}
    assert card["eval"]["started"] == "new" and (card["eval"]["passed"], card["eval"]["total"]) == (9, 10)
    assert card["speeds"] is None and card["edits"]["reject_rate"] is None

    empty = asyncio.run(mc.build_card(services, "unknown-model"))
    assert empty["tool_calls"]["calls"] == 0 and empty["tool_calls"]["measured"] is False
    assert empty["coding_bench"] is None and empty["eval"] is None and empty["profile"]["weak"] is False


def test_card_routes(isolated_settings):
    from engine.llm.catalogue.model_registry import ModelInfo
    from engine.main import create_app

    application = create_app()
    with TestClient(application, client=LOCAL) as api:
        services = application.state.services
        tt.forget_stores()
        models = {"m-tools": ModelInfo(name="m-tools", capabilities=["tools"]), "m-chat": ModelInfo(name="m-chat")}

        async def get(name):
            return models.get(name)

        async def list_models():
            return list(models.values())

        services.models.get = get
        services.models.list_models = list_models
        seed(services, "m-tools", [(tt.UNKNOWN_TOOL, "x")] * tt.MIN_SAMPLES)
        assert api.get("/api/models/card?name=missing").status_code == 404
        card = api.get("/api/models/card?name=m-tools").json()
        assert card["profile"]["weak"] is True and card["tool_calls"]["outcomes"] == {"unknown_tool": tt.MIN_SAMPLES}
        cards = api.get("/api/models/cards").json()
        assert set(cards) == {"m-tools"} and cards["m-tools"]["weak"] is True                # models without tools: no entry


TOOL_CODE_CALL = '```tool_code\nread_file(path="calc.py")\n```'           # read only by a family format


def run_two_turns(services, tmp_path, name, outcomes):
    """Two coding turns of the small model; turn 1 answers with a Gemma-style tool_code call in the text."""
    from engine.agents.chat.runner import ChatTurnRequest
    from tests.unit.agents.strategy.test_requirements_attempts import drain
    from tests.unit.agents.chat.test_workflow_examples import MODEL, make_project, runner_with_small_model

    (services.settings.paths.data_dir / tt.STATS_FILE).unlink(missing_ok=True)       # each scenario starts unmeasured
    tt.forget_stores()
    project = make_project(tmp_path / name)
    runner, fake, _ = runner_with_small_model(services, project, enabled=False)
    if outcomes:
        seed(services, MODEL, outcomes)

    async def scenario():
        conversation = services.conversations.create_conversation(model=MODEL)
        services.conversations.update_conversation(conversation["id"], code_folder=str(project))
        services.permissions.set_full_access(conversation["id"], True)
        fake.scripts = [{"message": {"content": TOOL_CODE_CALL}, "done": True},
                        {"message": {"content": "calc.py defines average."}, "done": True}]
        await drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation["id"], message="Look at calc.py",
                                                       model=MODEL, language="en")))
        fake.scripts = [{"message": {"content": "Nothing else to do."}, "done": True}]
        await drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation["id"], message="Anything else?",
                                                       model=MODEL, language="en")))
        await asyncio.gather(*runner._background, return_exceptions=True)
        return conversation

    conversation = asyncio.run(scenario())
    decisions = [e for run in runner.task_store.runs(conversation["id"]) for e in runner.task_store.events(run["id"])
                 if e["kind"] == "decision" and e.get("type") == "measured_model"]
    return list(fake.calls), decisions


def system_of(messages):
    return "\n".join(str(m.get("content")) for m in messages if m.get("role") == "system")


def test_two_turns_a_weak_model_gets_examples_repair_formats_and_a_decision(services, tmp_path):
    from engine.agents.tool_choice.few_shot import FEW_SHOT_SECTION

    header = FEW_SHOT_SECTION.splitlines()[0]
    weak_calls, weak_decisions = run_two_turns(services, tmp_path, "weak", [(tt.INVALID_JSON, "")] * tt.MIN_SAMPLES)
    plain_calls, plain_decisions = run_two_turns(services, tmp_path, "plain", [])
    fine_calls, fine_decisions = run_two_turns(services, tmp_path, "fine", [(tt.NATIVE, "")] * tt.MIN_SAMPLES)

    # Weak: the examples in every request of both turns, the call in the text executed, one decision per turn
    assert len(weak_calls) == 3 and all(header in system_of(call) for call in weak_calls)
    assert any(m.get("role") == "tool" for m in weak_calls[1]), "the tool_code call was not executed"
    assert len(weak_decisions) == 2 and "invalid" in weak_decisions[0]["text"]

    # Unmeasured and measured fine: no examples, the call stays text (one request per turn), no decision
    for calls, decisions in ((plain_calls, plain_decisions), (fine_calls, fine_decisions)):
        assert len(calls) == 2 and not decisions
        assert all(header not in system_of(call) for call in calls)
        assert not any(m.get("role") == "tool" for call in calls for m in call)
    # ...and the very same system prompt: measuring changes nothing until a model is measured weak
    # (only the project folder and the chat's workspace id differ between two chats)
    def normalised(calls, name):
        return [re.sub(r"workspace/[0-9a-f]{32}", "workspace/ID", system_of(call)).replace(f"/{name}/proj", "/proj")
                for call in calls]

    assert normalised(plain_calls, "plain") == normalised(fine_calls, "fine")
