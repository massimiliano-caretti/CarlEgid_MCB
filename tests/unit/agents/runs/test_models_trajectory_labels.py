"""
I7 labelled trajectories (engine/agents/runs/trajectory_labels.py; decision D12 pending, agent.trajectory_labels OFF):

  - label_for: pass (tests passed after the last edit), fail (stopped badly, tests failed, blocking findings,
    contradicted claims), unverified (no evidence), no label (user stop, question, crash, engine error);
  - off (default): no label is ever written;
  - THROUGH THE CHATRUNNER with the setting on: a verified fix is labelled "pass", a turn whose tests still fail is
    labelled "fail", undoing the first turn's restore point relabels it "reverted" (previous label kept);
  - the export (GET /api/runs/trajectories, owner only): stable format/version, chat-schema messages, secrets masked,
    only the owner's non-temporary chats, a network user gets 403.
"""

from __future__ import annotations

import asyncio
import json

import pytest
from fastapi.testclient import TestClient

from engine.agents.runs import trajectory_labels as tl

SECRET = "ghp_abcdefghijklmnopqrstuvwxyz0123456789"


@pytest.mark.parametrize("status, state, events, loop_stop, expected", [
    ("finished", {"verification": {"summary": {"tests_status": "passed"}}}, [], "", tl.PASS),
    ("finished", {"verification": {"summary": {"tests_status": "failed"}}}, [], "", tl.FAIL),
    ("finished", {}, [{"kind": "patch"}, {"kind": "test", "ok": True}], "", tl.PASS),
    ("finished", {}, [{"kind": "test", "ok": True}, {"kind": "patch"}], "", tl.UNVERIFIED),   # edited after the tests
    ("finished", {}, [{"kind": "patch"}, {"kind": "test", "ok": False}], "", tl.FAIL),
    ("finished", {}, [], "", tl.UNVERIFIED),
    ("finished", {"verification": {"summary": {"tests_status": "passed"}, "findings": [{"blocking": True}]}}, [], "",
     tl.FAIL),
    ("finished", {"verification": {"summary": {"tests_status": "passed"}}, "claims": {"contradicted": 1}}, [], "", tl.FAIL),
    ("stuck", {}, [], "", tl.FAIL), ("step_limit", {}, [], "", tl.FAIL), ("strategy_stop", {}, [], "", tl.FAIL),
    ("error", {}, [], "error", tl.FAIL),
    ("error", {}, [], "", None), ("user_stop", {}, [], "", None), ("question", {}, [], "", None),
    ("crash", {}, [], "", None),
])
def test_label_for(status, state, events, loop_stop, expected):
    found = tl.label_for(status, state, events, loop_stop)
    assert (found[0] if found else None) == expected


def failing_script():
    from tests.unit.agents.chat.test_workflow_examples import BUGGY, call

    return [call("read_file", path="calc.py"),
            call("write_file", path="calc.py", content=BUGGY + "\n# touched\n"),
            call("run_tests"),
            {"message": {"content": "I could not fix it."}, "done": True}]


def play(services, tmp_path, enabled):
    from engine.agents.chat.runner import ChatTurnRequest
    from tests.unit.agents.strategy.test_requirements_attempts import drain
    from tests.unit.agents.chat.test_workflow_examples import FIRST, MODEL, fix_script, make_project, runner_with_small_model

    project = make_project(tmp_path)
    runner, fake, _ = runner_with_small_model(services, project, enabled=False)
    services.settings.agent.trajectory_labels = enabled

    async def scenario():
        conversation = services.conversations.create_conversation(model=MODEL)
        services.conversations.update_conversation(conversation["id"], code_folder=str(project))
        services.permissions.set_full_access(conversation["id"], True)
        fake.scripts = fix_script()
        await drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation["id"], message=f"{FIRST} ({SECRET})",
                                                       model=MODEL, language="en", verification="light")))
        (project / "calc.py").write_text((project / "calc.py").read_text().replace("if not values", "if values is None"))
        fake.scripts = failing_script()
        await drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation["id"], model=MODEL, language="en",
                                                       message="The empty list still crashes in calc.py, fix it again",
                                                       verification="off")))
        await asyncio.gather(*runner._background, return_exceptions=True)
        return conversation

    conversation = asyncio.run(scenario())
    return runner, conversation


def test_off_by_default_writes_no_label(services, tmp_path):
    assert services.settings.agent.trajectory_labels is False
    runner, conversation = play(services, tmp_path, enabled=False)
    runs = runner.task_store.runs(conversation["id"])
    assert len(runs) == 2 and all(tl.PART not in runner.task_store.state(run["id"]) for run in runs)
    lines, summary = tl.export_labelled(services, runner.task_store)
    assert lines == [] and summary["lines"] == 0


def test_labels_revert_and_owner_only_export(services, tmp_path):
    from engine.main import create_app
    from tests.unit.llm.catalogue.test_model_card import LOCAL
    from tests.unit.llm.catalogue.test_models_model_queue import network_token

    runner, conversation = play(services, tmp_path, enabled=True)
    runs = runner.task_store.runs(conversation["id"])
    labels = [runner.task_store.state(run["id"]).get(tl.PART) for run in runs]
    assert [label["label"] for label in labels] == [tl.PASS, tl.FAIL], labels
    assert labels[0]["model"] == "m-small" and labels[0]["version"] == tl.VERSION

    # The user undoes the first turn: it becomes "reverted" (the later turn is undone too)
    checkpoint = runner.task_store.state(runs[0]["id"])["checkpoint"]["id"]
    services.checkpoints.restore(conversation["id"], checkpoint)
    relabelled = runner.task_store.state(runs[0]["id"])[tl.PART]
    assert relabelled["label"] == tl.REVERTED and relabelled["previous"] == tl.PASS

    # A temporary chat's labelled run is never exported
    temporary = services.conversations.create_conversation(model="m-small", temporary=True)
    temp_run = runner.task_store.begin_run(temporary["id"], None, request_text="x")
    runner.task_store.write(temp_run, parts={tl.PART: {"label": tl.PASS}})

    app = create_app()                                    # same data folder: the engine reads the same database
    with TestClient(app, client=LOCAL) as local:
        response = local.get("/api/runs/trajectories")
        only_fail = local.get("/api/runs/trajectories", params={"label": "fail"}).text.splitlines()
        lan, headers = network_token(app)
        assert lan.get("/api/runs/trajectories", headers=headers).status_code == 403
    assert response.status_code == 200 and "attachment" in response.headers["content-disposition"]
    rows = [json.loads(line) for line in response.text.splitlines()]
    summary, lines = rows[0]["summary"], rows[1:]
    assert summary["format"] == tl.FORMAT and summary["lines"] == 2 and summary["skipped"] == {"temporary_chat": 1}
    assert summary["secrets_masked"] >= 1 and SECRET not in response.text
    assert sorted(line["label"] for line in lines) in ([tl.FAIL, tl.REVERTED], [tl.REVERTED, tl.REVERTED])
    first = lines[0]
    assert first["format"] == tl.FORMAT and first["version"] == tl.VERSION and first["previous_label"] == tl.PASS
    assert first["messages"][0]["role"] == "user" and "secret masked" in first["messages"][0]["content"]
    assert any(m.get("tool_calls") for m in first["messages"] if m["role"] == "assistant")
    assert any(m["role"] == "tool" for m in first["messages"])
    assert len(first["conversation"]) == 12 and first["conversation"] not in conversation["id"]   # hashed chat id
    assert all(json.loads(line).get("label") in (None, tl.FAIL) for line in only_fail[1:])


def test_failures_that_were_already_there_are_not_a_failed_turn():
    # Run 9cb80432: one line added, 98 tests red before and after: labelled fail, the outcome said success
    state = {"verification": {"summary": {"tests_status": "only_pre_existing_failures"}, "findings": [
        {"kind": "pre_existing", "blocking": False, "message": "98 test(s) were already failing before the changes"}]}}
    events = [{"kind": "patch"}, {"kind": "test", "ok": False}]
    assert tl.label_for("finished", state, events)[0] == tl.UNVERIFIED
