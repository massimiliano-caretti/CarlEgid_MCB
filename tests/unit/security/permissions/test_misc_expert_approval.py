"""
D16: agent.expert_calls_approval ask | auto (default ask).

  ask   before EACH expert call the permission dialog shows endpoint, model and the exact (scrubbed) messages; it
        always asks (full access never covers it). Approved = sent; denied = nothing sent, logged as not approved,
        the turn goes on without advice.
  auto  today's behaviour: sent without asking.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

from engine.agents.strategy import expert_call as ec
from engine.security.permissions.permission_manager import ALLOW_ONCE, DENY
from tests.unit.agents.strategy.test_models_expert_call import KEY, SECRET, failing_then_fix, fake_transport


def configure(services, monkeypatch, approval=None):
    agent = services.settings.agent
    agent.expert_calls, agent.expert_endpoint, agent.expert_model = "on", "https://expert.example/v1", "big-expert"
    if approval is not None:
        agent.expert_calls_approval = approval
    monkeypatch.setenv(agent.expert_api_key_env_var, KEY)


def answering(services, decision, seen):
    """An emit that answers the expert-call permission dialogs like the user would."""
    async def emit(event):
        seen.append(event)
        if event.type == "permission_request" and event.data["tool"] == ec.PERMISSION_TOOL:
            services.permissions.resolve(event.data["request_id"], decision)
    return emit


def test_default_is_ask(services):
    from engine.core.settings import _build_settings

    assert _build_settings({}).agent.expert_calls_approval == "ask"
    assert ec.approval_mode(services.settings) == ec.APPROVAL_ASK
    assert ec.approval_mode(SimpleNamespace(agent=SimpleNamespace(expert_calls_approval="whatever"))) == ec.APPROVAL_ASK
    assert ec.approval_mode(SimpleNamespace(agent=SimpleNamespace(expert_calls_approval="auto"))) == ec.APPROVAL_AUTO


def test_ask_approved_shows_the_payload_then_sends(services, monkeypatch):
    configure(services, monkeypatch)
    sent = fake_transport(monkeypatch)
    seen = []
    session = ec.session_for(services, SimpleNamespace(restricted=False, conversation_id="d16a"), "task",
                             answering(services, ALLOW_ONCE, seen))
    services.permissions.set_full_access("d16a", True)                 # full access never covers an expert call
    reply = asyncio.run(session.ask(ec.STUCK, "4 steps", f"my token {SECRET}"))
    assert reply.startswith("Root cause") and len(sent) == 1
    [request] = [e for e in seen if e.type == "permission_request"]
    assert request.data["tool"] == "expert_call" and request.data["arguments"]["messages"] == sent[0]["messages"]
    assert SECRET not in request.data["summary"] and "secret masked" in request.data["summary"]
    assert "big-expert" in request.data["summary"] and request.data["summary_key"]
    assert [e.data["decision"] for e in seen if e.type == "permission_resolved"] == [ALLOW_ONCE]
    assert session.remaining == session.budget - 1 and session.denied == 0
    # each call asks again ("always allow" would not cover the next one either)
    asyncio.run(session.ask(ec.STUCK, "again", "payload"))
    assert len([e for e in seen if e.type == "permission_request"]) == 2 and len(sent) == 2


def test_ask_denied_sends_nothing_and_the_turn_goes_on(services, monkeypatch):
    configure(services, monkeypatch)
    sent = fake_transport(monkeypatch)
    seen, notes = [], []
    session = ec.session_for(services, SimpleNamespace(restricted=False, conversation_id="d16b"), "Fix it",
                             answering(services, DENY, seen))
    loop = SimpleNamespace(verification=SimpleNamespace(fix_rounds=2), _consecutive_failures={},
                           attempts=SimpleNamespace(resets=0, attempts_text=lambda: ""), _steps_without_progress=0,
                           requirements=None, recent_errors=[], tool_outputs=[], modified_files=[], task_recorder=None,
                           _trace=None, add_note=notes.append)
    asyncio.run(session.after_step(loop))
    assert sent == [] and notes == [] and session.denied == 1 and session.remaining == session.budget
    assert not [e for e in seen if e.type == "attachment"]                # no card: nothing was sent
    assert any("not approved" in str(e.data.get("text")) for e in seen if e.type == "status")
    row = json.loads((Path(services.settings.paths.data_dir) / ec.LOG_FILE).read_text().splitlines()[-1])
    assert row["approved"] is False and row["chars_sent"] == 0 and "messages" not in row


def test_auto_sends_without_asking(services, monkeypatch):
    configure(services, monkeypatch, approval="auto")
    sent = fake_transport(monkeypatch)
    seen = []
    session = ec.session_for(services, SimpleNamespace(restricted=False, conversation_id="d16c"), "task",
                             answering(services, DENY, seen))
    assert asyncio.run(session.ask(ec.STUCK, "", "payload")).startswith("Root cause")
    assert len(sent) == 1 and not [e for e in seen if e.type == "permission_request"]


def _play(services, tmp_path, decision):
    """Two coding turns through the ChatRunner; every expert dialog answered with `decision`."""
    from engine.agents.chat.runner import ChatTurnRequest
    from tests.unit.agents.chat.test_workflow_examples import FIRST, MODEL, make_project, runner_with_small_model

    project = make_project(tmp_path)
    runner, fake, _ = runner_with_small_model(services, project, enabled=False)

    async def scenario():
        conversation = services.conversations.create_conversation(model=MODEL)
        services.conversations.update_conversation(conversation["id"], code_folder=str(project))
        services.permissions.set_full_access(conversation["id"], True)
        turns = []
        for text in (FIRST, "Now fix the same bug again in calc.py if anything is left"):
            fake.scripts = failing_then_fix()
            events = []
            async for sse in runner.stream_turn(ChatTurnRequest(conversation_id=conversation["id"], message=text,
                                                                model=MODEL, language="en", verification="off")):
                event = json.loads(sse[6:])
                events.append(event)
                if event["type"] == "permission_request" and event["tool"] == ec.PERMISSION_TOOL:
                    services.permissions.resolve(event["request_id"], decision)
            turns.append(events)
        await asyncio.gather(*runner._background, return_exceptions=True)
        return turns

    return fake, asyncio.run(asyncio.wait_for(scenario(), 120))


def test_chat_turns_ask_approved(services, tmp_path, monkeypatch):
    configure(services, monkeypatch)
    sent = fake_transport(monkeypatch)
    fake, turns = _play(services, tmp_path, ALLOW_ONCE)
    asked = [e for t in turns for e in t if e["type"] == "permission_request" and e["tool"] == ec.PERMISSION_TOOL]
    assert asked and len(asked) == len(sent)                               # one dialog per call, every turn
    assert all(any(e["type"] == "permission_request" for e in t) for t in turns)
    assert any(str(m.get("content")).startswith("[Advice from the external expert") for c in fake.calls for m in c)
    assert not [e for t in turns for e in t if e["type"] == "error"]


def test_chat_turns_ask_denied(services, tmp_path, monkeypatch):
    configure(services, monkeypatch)
    sent = fake_transport(monkeypatch)
    fake, turns = _play(services, tmp_path, DENY)
    assert sent == []
    assert [e for t in turns for e in t if e["type"] == "permission_request" and e["tool"] == ec.PERMISSION_TOOL]
    assert not any("[Advice from the external expert" in str(m.get("content")) for c in fake.calls for m in c)
    assert all(any(e["type"] == "done" for e in t) for t in turns)          # the turns went on to the end
    assert not [e for t in turns for e in t if e["type"] == "error"]
