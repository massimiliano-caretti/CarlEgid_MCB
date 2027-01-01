"""
Away mode through the real ChatRunner with a scripted model (SG-9):

  turn 1  "vado via, procedi": the model asks a question (ask_user) and calls a risky tool; both are held, no dialog
          and no card reach the stream, the risky tool does NOT run, the safe work goes on and the turn ends with the
          model's summary; the step note told the model the user is away; one notice says what waits
  return  the card's answers: the user is back, the allowed action is approved once for exactly its call
  turn 2  the answers as the chat's next message: the model makes the allowed call again and it runs without a dialog
  turn 3  an ordinary message: a dialog is a dialog again
"""

from __future__ import annotations

import asyncio
import json

from engine.agents.away import desk as away_desk
from engine.agents.away.turn import HELD_ACTION, HELD_QUESTION, RETURN_NOTE, TURN_NOTE
from engine.api.routes.chat import away as away_routes
from tests.support.reliability_chat import (MODEL, DeployTool, SequenceTool, assert_clean, call_chunk, drain, final_chunk,
                                            offline)

QUESTION = {"question": "Which environment do I deploy to?", "options": ["staging", "production"], "recommended": 2,
            "details": ["safe", "the real one"], "why": "the release notes name it", "blocks": "the deploy"}


def contents(calls, index):
    return [str(m.get("content") or "") for m in calls[index]]


def test_an_away_turn_holds_the_question_and_the_risky_action_and_the_return_resumes_them(services):
    deploy = DeployTool()
    notes = SequenceTool("read_file", [("release notes: v2", True)], read_only=True)
    services.permissions.set_policy("read_file", "auto")
    tools = [services.tools.get("ask_user"), deploy, notes]
    scripted = offline(services, [
        [call_chunk("ask_user", QUESTION)],
        [call_chunk("deploy", {"target": "production"})],
        [call_chunk("read_file", {"path": "NOTES.md"})],
        [final_chunk("Notes read. Waiting for you: the environment and the deploy.")],
        # turn 2 (the user is back)
        [call_chunk("deploy", {"target": "production"})],
        [final_chunk("Deployed to production.")],
        # turn 3
        [call_chunk("deploy", {"target": "staging"})],
        [final_chunk("Staging refused.")],
    ], tools)
    notices = []

    from engine.agents.chat.runner import ChatRunner, ChatTurnRequest
    runner = ChatRunner(services)
    services.attention.needs_user = lambda moment, *args, **kwargs: notices.append((moment, args[2]))

    def turn(message, conversation_id=None):
        return asyncio.run(drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation_id, message=message,
                                                                    model=MODEL, language="it"))))

    first = turn("Vado via, procedi: leggi le note e fai il deploy.")
    assert_clean(first)
    conversation_id = next(e["conversation"]["id"] for e in first if e["type"] == "conversation")
    assert not [e for e in first if e["type"] == "permission_request"]
    assert not [e for e in first if e["type"] == "attachment" and e.get("file", {}).get("kind") == "choices"]
    assert deploy.runs == 0 and notes.runs == 1 and len(scripted.calls) == 4         # the turn went on to the end
    assert any(TURN_NOTE[:80] in text for text in contents(scripted.calls, 0))
    results = [str(m.get("content")) for m in scripted.calls[3] if m.get("role") == "tool"]
    assert any(HELD_QUESTION.format(what="the question is")[:60] in text for text in results), results
    assert any(HELD_ACTION[:40] in text for text in results), results
    desk = away_desk.desk_of(services, create=False)
    state = desk.state(conversation_id)
    assert state["away"] is True and [item["kind"] for item in state["items"]] == ["question", "permission"]
    question, action = state["items"]
    assert question["options"][question["recommended"]]["label"] == "production"
    assert question["why"] == "the release notes name it" and question["blocks"] == "the deploy"
    assert action["tool"] == "deploy" and action["arguments"] == {"target": "production"}
    assert notices and notices[-1][0] == "away_held"

    # The return card, through its route: the user is back, the deploy allowed
    answered = asyncio.run(away_routes.answer_away(
        conversation_id, away_routes.AwayAnswers(answers={question["id"]: "production"},
                                                 decisions={action["id"]: True}), user_id=None, services=services))
    assert answered["approved"] == 1 and "production" in answered["message"]
    assert asyncio.run(away_routes.away_state(conversation_id, user_id=None, services=services))["away"] is False

    second = turn(answered["message"], conversation_id)
    assert_clean(second)
    assert not [e for e in second if e["type"] == "permission_request"] and deploy.runs == 1
    assert any(RETURN_NOTE[:60] in text for text in contents(scripted.calls, 4))
    assert sum(TURN_NOTE[:60] in text for text in contents(scripted.calls, 4)) <= 1      # only turn 1's, kept

    asked = []
    third_stream = runner.stream_turn(ChatTurnRequest(conversation_id=conversation_id, message="Ora staging.",
                                                      model=MODEL, language="it"))

    def refuse(event):
        asked.append(event)
        services.permissions.resolve(event["request_id"], "deny")
    third = asyncio.run(drain(third_stream, on_permission=refuse))
    assert_clean(third)
    assert asked and deploy.runs == 1                                  # back: the dialog, refused, nothing ran
    assert json.loads((services.settings.paths.data_dir / "away" / "away.json").read_text())["chats"] == {}


def test_the_switch_routes_answer_only_the_chats_owner(services):
    import pytest
    from fastapi import HTTPException

    chat = services.conversations.create_conversation(user_id="u1")
    on = asyncio.run(away_routes.switch_away(chat["id"], away_routes.AwaySwitch(away=True), user_id="u1",
                                             services=services))
    assert on["away"] is True and on["via"] == "toggle" and services.permissions.away.of(chat["id"])
    with pytest.raises(HTTPException):
        asyncio.run(away_routes.away_state(chat["id"], user_id="u2", services=services))
    off = asyncio.run(away_routes.switch_away(chat["id"], away_routes.AwaySwitch(away=False), user_id="u1",
                                              services=services))
    assert off["away"] is False and not services.permissions.away.of(chat["id"])


def test_a_chat_nobody_left_reads_and_writes_nothing(services):
    chat = services.conversations.create_conversation()
    state = asyncio.run(away_routes.away_state(chat["id"], user_id=None, services=services))
    assert state == {"away": False, "since": None, "via": None, "items": []}
    assert services.permissions.away.desk is None and not (services.settings.paths.data_dir / "away").exists()
