"""
A delegated run that asks the user a question (engine/agents/delegation/waiting.py, engine/tools/orchestration/delegation.py).

Live bug 2026-10-11 (qwen3.5:4b): "@teacher preparami un corso..." -> delegate_task(teacher) -> the teacher called
ask_user -> delegate_task returned "status WAITING" with the choices card buried in the sub-agent's tool result, and
the MAIN model then wrote a made-up summary ("the teacher agent started generating the full PDF...").

  - WAITING ends the main turn right there: the sub-agent's question is the last word, its options are ONE choices
    card on the main delegate_task result (stored, so it reappears on reload), the main model is not called again;
  - the user's next message continues THE SAME run (its transcript, brief and step budget) before the main model
    writes anything, as a delegate_task call with continue=<run>; the run finishes and the main model reports it;
  - a new question of the continued run ends that turn again; regenerate / unattended turns drop the waiting run;
  - delegate_parallel: one run WAITING ends the turn on its question, the other reports stay in the result;
  - a turn without a waiting run is untouched (no opening call).
"""

from __future__ import annotations

import asyncio
import json

import pytest

from tests.unit.agents.chat.test_agents_turns import setup
from tests.unit.domains.framework.test_framework_domain_agents import _with_delegation
from tests.unit.domains.framework.test_framework_on_demand import _requests, _turn
from tests.unit.agents.chat.test_workflow_examples import MODEL, call

REQUEST = "@teacher preparami un corso di 4 lezioni sulla fotosintesi con video"
QUESTION = "Qual è il tuo livello di preparazione sulla fotosintesi?"
OPTIONS = ["Principiante", "Intermedio", "Avanzato"]
FABRICATED = "L'agente teacher ha avviato la generazione del materiale completo in formato PDF"
COURSE = "Corso pronto: 4 lezioni sulla fotosintesi per principianti, ognuna con un video."
SUMMARY = "Il teacher ha preparato il corso di 4 lezioni per un principiante."


@pytest.fixture(autouse=True)
def no_waiting_runs():
    from engine.agents.delegation import waiting
    from engine.domains.framework import dependencies

    waiting.clear()
    dependencies.clear_cache()
    yield
    waiting.clear()
    dependencies.clear_cache()


def _teacher_chat(services, tmp_path, monkeypatch):
    from engine.domains.framework import registry

    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    services.settings.agent.domain_agents_disabled = sorted(registry.domain_names() - {"teacher"})
    services.tool_selector.select = _with_delegation(services)
    services.permissions.set_policy("delegate_task", "auto")
    services.permissions.set_policy("delegate_parallel", "auto")
    chat = services.conversations.create_conversation(model=MODEL)
    return runner, fake, seen, chat


def _is_teacher(item) -> bool:
    return "teach_course" in item["tools"]


def _choices(events):
    return [e["file"] for e in events if e.get("type") == "attachment" and e["file"].get("kind") == "choices"]


def _assistant_texts(services, chat_id):
    return [m.get("content") or "" for m in services.conversations.list_messages(chat_id) if m["role"] == "assistant"]


def test_waiting_run_ends_the_turn_and_the_answer_continues_the_same_run(services, tmp_path, monkeypatch):
    from engine.agents.delegation import waiting

    runner, fake, seen, chat = _teacher_chat(services, tmp_path, monkeypatch)

    # Turn 1: the teacher asks; the turn ends on its question, the fabricated answer is never requested
    start = len(seen)
    events = _turn(runner, fake, chat, REQUEST, scripts=[
        call("delegate_task", agent="teacher", task="Prepara un corso di 4 lezioni sulla fotosintesi con video"),
        call("ask_user", question=QUESTION, options=OPTIONS),
        {"message": {"content": FABRICATED}, "done": True}])
    assert fake.scripts == [{"message": {"content": FABRICATED}, "done": True}]     # main model not called again
    requests = _requests(seen, start)
    assert [_is_teacher(r) for r in requests] == [False, True]
    cards = _choices(events)
    assert len(cards) == 1 and cards[0]["options"] == OPTIONS                      # one card, not two
    messages = services.conversations.list_messages(chat["id"])
    assert messages[-1]["role"] == "assistant" and messages[-1]["content"] == QUESTION
    result = next(m for m in messages if m["role"] == "tool" and m.get("tool_name") == "delegate_task")
    assert "status WAITING" in result["content"] and "the turn ends here" in result["content"]
    assert [a.get("options") for a in result.get("attachments") or [] if a.get("kind") == "choices"] == [OPTIONS]
    assert not any(FABRICATED in text for text in _assistant_texts(services, chat["id"]))
    held = waiting.peek(chat["id"])
    assert held is not None and held.run.run_id == "teacher-1" and held.question == QUESTION
    assert any(m.get("tool_name") == "ask_user" for m in held.run.loop._transcript._messages)   # the run's own state
    teacher_brief = requests[1]["messages"][1]["content"]

    # Turn 2: "Principiante" goes to the SAME teacher run first, then the main model reports what it did
    start = len(seen)
    events = _turn(runner, fake, chat, "Principiante", scripts=[{"message": {"content": COURSE}, "done": True},
                                                               {"message": {"content": SUMMARY}, "done": True}])
    assert fake.scripts == []
    requests = _requests(seen, start)
    assert [_is_teacher(r) for r in requests] == [True, False]
    continued = requests[0]["messages"]
    assert continued[1]["content"] == teacher_brief                               # same run, same first message
    # The question goes with the answer (the 8k test window keeps only the brief and the note of this big agent)
    assert continued[-1] == {"role": "user", "content": f'[The user\'s answer to your question "{QUESTION}"] Principiante'}
    main = json.dumps(requests[1]["messages"], ensure_ascii=False)
    assert "status COMPLETE" in main and COURSE in main
    messages = services.conversations.list_messages(chat["id"])
    opening = [m for m in messages if m["role"] == "assistant" and m.get("tool_calls")][-1]
    assert opening["tool_calls"][0]["name"] == "delegate_task"
    assert opening["tool_calls"][0]["arguments"] == {"agent": "teacher", "task": "Principiante", "continue": "teacher-1"}
    assert messages[-1]["content"] == SUMMARY and waiting.peek(chat["id"]) is None
    assert not _choices(events)


def test_continued_run_that_asks_again_ends_that_turn_too(services, tmp_path, monkeypatch):
    from engine.agents.delegation import waiting

    runner, fake, seen, chat = _teacher_chat(services, tmp_path, monkeypatch)
    _turn(runner, fake, chat, REQUEST, scripts=[call("delegate_task", agent="teacher", task="corso fotosintesi"),
                                               call("ask_user", question=QUESTION, options=OPTIONS)])
    second = "Quanti minuti per lezione?"
    events = _turn(runner, fake, chat, "Principiante", scripts=[
        call("ask_user", question=second, options=["30", "60"]), {"message": {"content": FABRICATED}, "done": True}])
    assert fake.scripts == [{"message": {"content": FABRICATED}, "done": True}]
    assert [c["options"] for c in _choices(events)] == [["30", "60"]]
    assert _assistant_texts(services, chat["id"])[-1] == second
    assert waiting.peek(chat["id"]).run.run_id == "teacher-1"


def test_regenerate_or_unattended_turn_drops_the_waiting_run(services, tmp_path, monkeypatch):
    from engine.agents.delegation import waiting

    runner, fake, seen, chat = _teacher_chat(services, tmp_path, monkeypatch)
    _turn(runner, fake, chat, REQUEST, scripts=[call("delegate_task", agent="teacher", task="corso fotosintesi"),
                                               call("ask_user", question=QUESTION, options=OPTIONS)])
    assert waiting.peek(chat["id"]) is not None
    start = len(seen)
    _turn(runner, fake, chat, "Principiante", scripts=[{"message": {"content": "Ok."}, "done": True}], autonomous=True)
    assert waiting.peek(chat["id"]) is None
    assert not any(_is_teacher(r) for r in _requests(seen, start))               # no continuation in that turn


def test_turn_without_a_waiting_run_has_no_opening_call(services, tmp_path, monkeypatch):
    runner, fake, seen, chat = _teacher_chat(services, tmp_path, monkeypatch)
    _turn(runner, fake, chat, "tell me about the history of rome please")
    messages = services.conversations.list_messages(chat["id"])
    assert not any(m.get("tool_calls") for m in messages) and messages[-1]["content"] == "Done."


def _tool_context(services, chat_id, events, interactive=True):
    from engine.agents.delegation.turn import DelegationTurn
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        events.append(event)

    context = ToolContext(conversation_id=chat_id, model_name=MODEL, services=services, emit=emit,
                          interactive=interactive)
    context.delegation = DelegationTurn(request_text=REQUEST)
    return context


def test_delegate_parallel_with_one_waiting_run(services, tmp_path, monkeypatch):
    from engine.agents.delegation import waiting
    from engine.tools.orchestration.delegation import DelegateParallelTool

    runner, fake, seen, chat = _teacher_chat(services, tmp_path, monkeypatch)
    events: list = []
    context = _tool_context(services, chat["id"], events)
    fake.scripts = [{"message": {"content": "Photosynthesis: light + CO2 + water -> glucose + O2."}, "done": True},
                    call("ask_user", question=QUESTION, options=OPTIONS)]
    result = asyncio.run(DelegateParallelTool().run({"tasks": [
        {"agent": "researcher", "task": "summarise photosynthesis"},
        {"agent": "teacher", "task": "a 4-lesson course on photosynthesis"}]}, context))
    assert result.end_turn and result.end_text == QUESTION and result.choices == OPTIONS
    assert "light + CO2" in result.output and "status WAITING" in result.output
    assert not [e for e in events if e.type == "attachment" and e.data["file"].get("kind") == "choices"]
    assert waiting.peek(chat["id"]).run.agent == "teacher"


def test_unattended_or_nested_question_is_forwarded_but_not_kept(services, tmp_path, monkeypatch):
    from engine.agents.delegation import waiting
    from engine.tools.orchestration.delegation import DelegateTaskTool

    runner, fake, seen, chat = _teacher_chat(services, tmp_path, monkeypatch)
    context = _tool_context(services, chat["id"], [], interactive=False)
    fake.scripts = [call("ask_user", question=QUESTION, options=OPTIONS)]
    result = asyncio.run(DelegateTaskTool().run({"agent": "teacher", "task": "corso"}, context))
    assert result.end_turn and result.choices == OPTIONS and waiting.peek(chat["id"]) is None


def test_finished_run_result_unchanged(services, tmp_path, monkeypatch):
    from engine.tools.orchestration.delegation import DelegateTaskTool

    runner, fake, seen, chat = _teacher_chat(services, tmp_path, monkeypatch)
    context = _tool_context(services, chat["id"], [])
    fake.scripts = [{"message": {"content": "Done: the course."}, "done": True}]
    result = asyncio.run(DelegateTaskTool().run({"agent": "teacher", "task": "corso"}, context))
    assert not result.end_turn and result.choices is None and result.end_text is None
    assert "status COMPLETE" in result.output and "turn ends here" not in result.output
