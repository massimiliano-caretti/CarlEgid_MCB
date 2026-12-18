"""
I23 model x task table in the model cards (engine/llm/catalogue/model_tasks.py):

  - the kind of a turn (coding, documents, research, tools, chat) and whether it counts as a success / failure / not
    at all (user stop, question, engine error);
  - the store: counts per model|machine and kind, amendments (regenerate, revert) once, "not enough data" below
    MIN_SAMPLES, the file survives a restart;
  - the card section ("tasks") and GET /api/models/card;
  - THROUGH THE CHATRUNNER: a verified coding turn and a chat turn are counted for the model; regenerating the chat
    answer turns its success into a failure; undoing the coding turn's restore point does the same; nothing in the
    prompts changes (measurement only).
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from engine.llm.catalogue import model_tasks as mt


def fake_loop(*, coding=False, tools=(), stop="finished", last_test_ok=None, invalid=0, model="m", unrecovered=None):
    return SimpleNamespace(_config=SimpleNamespace(model=SimpleNamespace(name=model), coding=coding),
                           tool_log=[(name, ok) for name, ok in tools], stop_reason=stop, last_test_ok=last_test_ok,
                           invalid_tool_calls=invalid, unrecovered_tool_calls=invalid if unrecovered is None else unrecovered)


@pytest.mark.parametrize("coding, tools, documents, kind", [
    (True, ["web_search"], True, mt.CODING),
    (False, ["search_documents"], False, mt.DOCUMENTS),
    (False, [], True, mt.DOCUMENTS),
    (False, ["web_search", "fetch_webpage"], False, mt.RESEARCH),
    (False, ["run_python"], False, mt.TOOLS),
    (False, [], False, mt.CHAT),
])
def test_task_kind(coding, tools, documents, kind):
    assert mt.task_kind(coding, tools, documents) == kind


@pytest.mark.parametrize("status, loop, expected", [
    ("finished", fake_loop(tools=[("read_file", True)]), True),
    ("finished", fake_loop(coding=True, last_test_ok=False), False),                 # tests failed at the end
    ("finished", fake_loop(invalid=1), False),                                       # invalid tool calls
    ("finished", fake_loop(tools=[("read_file", True)], invalid=1, unrecovered=0), True),  # ...that it recovered from
    ("finished", fake_loop(), True),                                                 # a clean pure chat turn
    ("finished", fake_loop(coding=True), None),                                      # coding, no tool, no test
    ("finished", fake_loop(tools=[("a", True), ("b", False)]), False),               # ended with a tool error
    ("stuck", fake_loop(), False), ("step_limit", fake_loop(), False), ("strategy_stop", fake_loop(), False),
    ("error", fake_loop(stop="error"), False),                                       # its calls kept failing
    ("error", fake_loop(stop=""), None),                                             # engine exception: not its fault
    ("user_stop", fake_loop(), None), ("question", fake_loop(), None), ("crash", fake_loop(), None),
    ("finished", None, None),
])
def test_turn_success(status, loop, expected):
    assert mt.turn_success(status, loop) is expected


def test_store_counts_amends_and_thresholds(tmp_path):
    store = mt.TaskStatsStore(tmp_path / "model_tasks.json")
    for success in (True, True, False):
        store.record("m", "gpu8", mt.CODING, success)
    store.record("m", "gpu24", mt.CODING, False)                          # another machine: separate
    store.amend("m", "gpu8", mt.CODING)
    table = store.table("m", "gpu8", min_samples=3)
    assert table["kinds"][mt.CODING] == {"turns": 3, "ok": 1, "failed": 2, "measured": True, "success_rate": 0.333}
    assert table["kinds"][mt.CHAT] == {"turns": 0, "ok": 0, "failed": 0, "measured": False, "success_rate": None}
    assert store.table("m", "gpu8", min_samples=4)["kinds"][mt.CODING]["success_rate"] is None   # not enough data
    reread = mt.TaskStatsStore(tmp_path / "model_tasks.json")             # survives a restart
    assert reread.table("m", "gpu8", 3) == table
    store.record("m", "gpu8", "unknown-kind", True)                        # ignored
    assert json.loads((tmp_path / "model_tasks.json").read_text())["version"] == mt.STORE_VERSION


def test_card_section_and_route(isolated_settings, monkeypatch):
    from engine.agents.strategy.strategy_budget import current_machine
    from engine.llm.catalogue.model_registry import ModelInfo
    from engine.main import create_app
    from tests.unit.llm.catalogue.test_model_card import LOCAL

    mt.forget_stores()
    monkeypatch.setattr(mt, "MIN_SAMPLES", 2)
    app = create_app()
    with TestClient(app, client=LOCAL) as api:
        services = app.state.services

        async def get(name):
            return ModelInfo(name=name, capabilities=["tools"]) if name == "m-tasks" else None

        services.models.get = get
        machine = asyncio.run(current_machine(services))
        store = mt.store_for(services)
        store.record("m-tasks", machine, mt.CODING, True)
        store.record("m-tasks", machine, mt.CODING, False)
        store.record("m-tasks", machine, mt.CHAT, True)
        card = api.get("/api/models/card", params={"name": "m-tasks"}).json()
    tasks = card["tasks"]
    assert tasks["min_samples"] == 2
    (row,) = tasks["rows"]                                   # recorded without an identity: the unknown row (EV-8)
    assert (row["digest"], row["runtime"], row["context"]) == (mt.UNKNOWN,) * 3
    cells = row["cells"]
    assert cells["coding"]["success_rate"] == 0.5 and cells["coding"]["measured"] is True
    assert cells["chat"]["success_rate"] is None and cells["chat"]["turns"] == 1 and cells["chat"]["n"] == 1
    assert cells["research"]["state"] == mt.UNTESTED


# --------------------------------------------------------------------------- #
# Through the ChatRunner
# --------------------------------------------------------------------------- #

def test_turns_are_counted_and_amended_by_regenerate_and_revert(services, tmp_path):
    from engine.agents.chat.runner import ChatTurnRequest
    from engine.agents.strategy.strategy_budget import current_machine
    from tests.unit.agents.strategy.test_requirements_attempts import drain
    from tests.unit.agents.chat.test_workflow_examples import FIRST, MODEL, fix_script, make_project, runner_with_small_model

    mt.forget_stores()
    project = make_project(tmp_path)
    runner, fake, _ = runner_with_small_model(services, project, enabled=False)

    async def scenario():
        conversation = services.conversations.create_conversation(model=MODEL)
        services.conversations.update_conversation(conversation["id"], code_folder=str(project))
        services.permissions.set_full_access(conversation["id"], True)
        fake.scripts = fix_script()
        await drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation["id"], message=FIRST, model=MODEL,
                                                       language="en", verification="light")))
        chat = services.conversations.create_conversation(model=MODEL)          # no project: plain chat turns
        fake.scripts = [{"message": {"content": "You're welcome."}, "done": True}]
        await drain(runner.stream_turn(ChatTurnRequest(conversation_id=chat["id"], message="thanks a lot",
                                                       model=MODEL, language="en")))
        fake.scripts = [{"message": {"content": "You are welcome!"}, "done": True}]
        await drain(runner.stream_turn(ChatTurnRequest(conversation_id=chat["id"], message="", model=MODEL,
                                                       language="en", regenerate=True)))
        await asyncio.gather(*runner._background, return_exceptions=True)
        return conversation, chat, await current_machine(services)

    conversation, chat, machine = asyncio.run(scenario())
    runs = runner.task_store.runs(conversation["id"])
    counted = [runner.task_store.state(run["id"]).get(mt.PART)
               for run in runs + runner.task_store.runs(chat["id"])]
    assert [c["kind"] for c in counted] == [mt.CODING, mt.CHAT, mt.CHAT], counted
    assert counted[0]["success"] is True and counted[0]["model"] == MODEL
    assert counted[1]["amended"] == "regenerated" and counted[2]["amended"] == ""
    table = mt.store_for(services).table(MODEL, machine, 1)["kinds"]
    assert table[mt.CODING] == {"turns": 1, "ok": 1, "failed": 0, "measured": True, "success_rate": 1.0}
    # a clean plain answer is the chat kind's success (owner 2026-10-29): the regenerated one becomes a failure
    assert counted[1]["outcome"] == counted[2]["outcome"] == mt.SUCCESS
    assert (table[mt.CHAT]["ok"], table[mt.CHAT]["failed"]) == (1, 1)
    assert "unverified" not in table[mt.CHAT] and "rejected" not in table[mt.CHAT]

    # Undoing the coding turn's changes (restore point) turns its success into a failure, once
    checkpoint = runner.task_store.state(runs[0]["id"])["checkpoint"]["id"]
    services.checkpoints.restore(conversation["id"], checkpoint)
    assert runner.task_store.state(runs[0]["id"])[mt.PART]["amended"] == "reverted"
    assert mt.store_for(services).table(MODEL, machine, 1)["kinds"][mt.CODING]["failed"] == 1
    assert mt.amend_run(services, runner.task_store, runs[0]["id"], "again") is False
