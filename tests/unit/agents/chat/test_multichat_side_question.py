"""
Side question while a turn runs, "/btw <question>" (engine/agents/chat/side_question.py, POST /api/chat/{id}/btw):

  - answered apart with a read-only excerpt of the chat, no tools; nothing saved in the chat;
  - while a turn runs (multi-turn ChatRunner test): the answer arrives before the turn ends, on the turn's model; the
    turn is neither stopped nor steered (its later model calls never contain the question or the answer);
  - the model: the running turn's, else the loaded one, else the chat's, else the default;
  - routes: per user (another user's chat: 404), empty question 400, server.side_questions off 404.
"""

from __future__ import annotations

import asyncio

from fastapi.testclient import TestClient

from engine.agents.chat import side_question
from engine.llm.catalogue.model_registry import ModelInfo
from tests.unit.llm.catalogue.test_models_model_queue import network_token


def test_chat_excerpt_keeps_the_most_recent_text():
    messages = [{"role": "user", "content": "old " * 2000}, {"role": "tool", "content": "tool output"},
                {"role": "assistant", "content": "middle answer"}, {"role": "user", "content": "latest question"}]
    excerpt = side_question.chat_excerpt(messages, limit=200)
    assert excerpt.endswith("User: latest question") and "Assistant: middle answer" in excerpt
    assert "tool output" not in excerpt and "old" not in excerpt


class Recorder:
    def __init__(self, answer="A short side answer."):
        self.calls = []
        self.answer = answer

    async def chat(self, model, messages, tools=None, think=None, options=None, **kwargs):
        self.calls.append({"model": model, "messages": messages, "tools": tools, "options": options})
        return {"content": self.answer}


def installed(services, *names):
    async def get(name):
        return ModelInfo(name=name, capabilities=["tools"], context_length=8192) if name in names else None
    services.models.get = get


def test_answer_apart_nothing_saved(services):
    from engine.agents.chat.runner import ChatRunner

    runner = ChatRunner(services)
    chat = services.conversations.create_conversation(model="chat-model:7b", title="Trip")
    services.conversations.add_message(chat["id"], "user", "Plan a trip to Rome")
    services.conversations.add_message(chat["id"], "assistant", "Day 1: Colosseum.")
    installed(services, "chat-model:7b")
    fake = Recorder()
    services.ollama.chat = fake.chat
    result = asyncio.run(side_question.answer(services, runner, chat, "  how far is Ostia?  "))
    assert result == {"answer": "A short side answer.", "model": "chat-model:7b"}
    call = fake.calls[0]
    assert call["tools"] is None and call["options"]["num_predict"] == side_question.MAX_ANSWER_TOKENS
    system = call["messages"][0]["content"]
    assert system.startswith(side_question.SIDE_PROMPT)                         # oriented in time and space too
    assert "## Time and space orientation" in system and "- Now: " in system and "location of the computer" in system
    assert "Day 1: Colosseum." in call["messages"][1]["content"] and call["messages"][1]["content"].endswith("how far is Ostia?")
    assert len(services.conversations.list_messages(chat["id"])) == 2            # nothing added to the chat


def test_model_choice_order(services):
    from engine.agents.chat.runner import ChatRunner

    runner = ChatRunner(services)
    chat = services.conversations.create_conversation(model="auto")
    installed(services, "resident:4b", "turn:14b", services.settings.ollama.default_model)
    fake = Recorder()
    services.ollama.chat = fake.chat

    class Resident:
        name = "resident:4b"

    async def resident_model():
        return Resident()

    services.residency.resident_model = resident_model
    assert asyncio.run(side_question.answer(services, runner, chat, "q"))["model"] == "resident:4b"
    runner._turn_models[chat["id"]] = "turn:14b"
    assert asyncio.run(side_question.answer(services, runner, chat, "q"))["model"] == "turn:14b"

    async def nothing_loaded():
        return None

    services.residency.resident_model = nothing_loaded
    runner._turn_models.clear()
    assert asyncio.run(side_question.answer(services, runner, chat, "q"))["model"] == services.settings.ollama.default_model


class GatedTurn:
    """The turn's first model call waits for the gate; the side question's call answers at once."""

    def __init__(self):
        self.gate = asyncio.Event()
        self.stream_calls: list[list[dict]] = []
        self.side_calls: list[dict] = []

    def chat_stream(self, model, messages, tools=None, think=None, options=None, **kwargs):
        self.stream_calls.append([dict(m) for m in messages])
        first = len(self.stream_calls) == 1

        async def stream():
            if first:
                await self.gate.wait()
            yield {"message": {"content": "The turn's answer."}, "done": True}
        return stream()

    async def chat(self, model, messages, tools=None, think=None, options=None, **kwargs):
        if messages and messages[0].get("content", "").startswith(side_question.SIDE_PROMPT):
            self.side_calls.append({"model": model, "messages": messages})
            return {"content": "Ostia is about 30 km away."}
        return {"content": ""}


def test_side_question_while_a_turn_runs_does_not_touch_it(services, tmp_path):
    from engine.agents.chat.runner import ChatTurnRequest
    from tests.unit.agents.strategy.test_requirements_attempts import drain
    from tests.unit.agents.chat.test_workflow_examples import MODEL, make_project, runner_with_small_model

    runner, _, _ = runner_with_small_model(services, make_project(tmp_path), enabled=False)
    fake = GatedTurn()
    services.ollama.chat_stream = fake.chat_stream
    services.ollama.chat = fake.chat

    async def scenario():
        chat = services.conversations.create_conversation(model=MODEL, title="Trip")
        turn = asyncio.create_task(drain(runner.stream_turn(ChatTurnRequest(
            conversation_id=chat["id"], message="Plan a trip to Rome", model=MODEL, language="en"))))
        for _ in range(300):
            if fake.stream_calls:
                break
            await asyncio.sleep(0.01)
        answer = await side_question.answer(services, runner, chat, "how far is Ostia?")
        still_running = runner.is_busy(chat["id"]) and not turn.done()
        inbox = list(runner._inboxes.get(chat["id"], []))
        fake.gate.set()
        events = await turn
        await asyncio.gather(*runner._background, return_exceptions=True)
        return chat, answer, still_running, inbox, events

    chat, answer, still_running, inbox, events = asyncio.run(scenario())
    assert answer == {"answer": "Ostia is about 30 km away.", "model": MODEL}
    assert still_running and inbox == []
    assert "Plan a trip to Rome" in fake.side_calls[0]["messages"][1]["content"]      # the chat as context
    assert not any("Ostia" in str(m.get("content")) for call in fake.stream_calls for m in call)
    stored = services.conversations.list_messages(chat["id"])
    assert [m["role"] for m in stored] == ["user", "assistant"] and stored[1]["content"] == "The turn's answer."
    assert not any(e.get("type") == "error" for e in events)


def test_routes(isolated_settings):
    from engine.main import create_app
    from tests.unit.llm.catalogue.test_model_card import LOCAL

    app = create_app()
    with TestClient(app, client=LOCAL) as local:
        services = app.state.services
        installed(services, services.settings.ollama.default_model)
        services.ollama.chat = Recorder("Yes.").chat
        mine = services.conversations.create_conversation(title="Mine")
        answered = local.post(f"/api/chat/{mine['id']}/btw", json={"question": "is it raining?"})
        assert answered.status_code == 200 and answered.json()["answer"] == "Yes."
        assert local.post(f"/api/chat/{mine['id']}/btw", json={"question": "  "}).status_code == 400
        lan, headers = network_token(app)
        assert lan.post(f"/api/chat/{mine['id']}/btw", json={"question": "x"}, headers=headers).status_code == 404
        services.settings.server.side_questions = False
        assert local.post(f"/api/chat/{mine['id']}/btw", json={"question": "x"}).status_code == 404
        assert services.conversations.list_messages(mine["id"]) == []
