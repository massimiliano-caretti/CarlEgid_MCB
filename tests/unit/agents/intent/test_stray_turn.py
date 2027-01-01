"""
The stray-message check through the real ChatRunner (engine/agents/intent/stray_turn.py), a whole
sequence:

  1. a coding turn leaves the todo list open
  2. a folder's name alone -> the note tells the model to ask ONE question (the folder of that name is a reading, the
     ignore option is always there); the fake model calls ask_user and the card carries the ignore option
  3. told to ignore it and go on -> the note tells it to continue the work in progress (the todo list named)
  4. the chat renamed to that name -> the next turn's note explains the earlier message, once
  5. a further turn: no note

Plus: the setting off sends byte-identical prompts, an autonomous turn never gets the note, and the turn that asks
spends the Intent Contract's one question (clarify.py never asks a second one).
"""

from __future__ import annotations

import re

from engine.agents.chat.runner import ChatRunner, ChatTurnRequest
from engine.agents.review.todos import TODO_STORE

from tests.support.reliability_chat import MODEL, call_chunk, drain, final_chunk, offline, run

TODOS = [{"id": "1", "text": "Fix the parser", "status": "done"},
         {"id": "2", "text": "Run the test battery", "status": "in_progress"},
         {"id": "3", "text": "Update the changelog", "status": "pending"}]
ASK = {"question": "Cosa intendevi con DIGITAL_GARDEN?",
       "options": ["Mettere lì i file del parser", "Usarla come progetto di esempio",
                   "Ignore it and continue the current work"],
       "details": ["La cartella c'è già", "Un esempio da mostrare", "Torno al lavoro di prima"], "recommended": 1}


def _first_call_text(calls, index: int) -> str:
    return "\n".join(str(m.get("content") or "") for m in calls[index])


def _tools(services):
    return [services.tools.get("update_todos"), services.tools.get("ask_user"), services.tools.get("read_file")]


def _turn(runner, chat, message, **extra):
    return run(drain(runner.stream_turn(ChatTurnRequest(conversation_id=chat, message=message, model=MODEL, **extra))))


def test_the_whole_sequence_asks_once_continues_and_explains_the_rename(services, tmp_path, monkeypatch):
    home = tmp_path / "home"
    (home / "DIGITAL_GARDEN").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    scripted = offline(services, [
        [call_chunk("update_todos", {"items": TODOS})], [final_chunk("Sto riparando il parser: i test sono partiti.")],
        [final_chunk("I test girano in background; il changelog viene dopo.")],     # the open-todos reminder
        [call_chunk("ask_user", ASK)],
        [final_chunk("Va bene, lo ignoro e torno ai test del parser.")],
        [final_chunk("Ecco, è il titolo nuovo della chat. I test sono a metà.")],
        [final_chunk("Fatto.")],
    ], _tools(services))
    runner = ChatRunner(services)

    first = _turn(runner, None, "Ripara il parser e manda in esecuzione i test")
    chat = first[0]["conversation"]["id"]
    assert first[-1]["type"] == "done" and TODO_STORE.unfinished(chat)
    asked_at = len(scripted.calls)
    second = _turn(runner, chat, "DIGITAL_GARDEN")
    note = _first_call_text(scripted.calls, asked_at)
    assert "## Message that may be a mistake" in note and 'only: "DIGITAL_GARDEN"' in note
    assert "the todo list has 2 open items, now \"Run the test battery\"" in note
    assert str(home / "DIGITAL_GARDEN") in note
    assert "Ignore it and continue the current work" in note and "ONE ask_user question" in note
    cards = [e["file"] for e in second if e["type"] == "attachment" and e["file"].get("kind") == "choices"]
    assert cards and "Ignore it and continue the current work" in cards[0]["options"]
    assert second[-1]["type"] == "done"

    answer_at = len(scripted.calls)
    third = _turn(runner, chat, "LASCIA PERDERE VAI AVANTI")
    note = _first_call_text(scripted.calls, answer_at)
    assert "## Message to ignore" in note and 'ignore the message "DIGITAL_GARDEN"' in note
    assert "Run the test battery" in note and "## Message that may be a mistake" not in note.split("LASCIA PERDERE")[-1]
    assert third[-1]["type"] == "done"

    services.conversations.update_conversation(chat, title="DIGITAL_GARDEN")        # /rename DIGITAL_GARDEN
    renamed_at = len(scripted.calls)
    _turn(runner, chat, "Allora, come vanno i test del parser")
    note = _first_call_text(scripted.calls, renamed_at)
    assert "## Earlier message explained" in note and 'renamed to "DIGITAL_GARDEN"' in note

    last_at = len(scripted.calls)
    fifth = _turn(runner, chat, "Bene, adesso scrivi il changelog")
    note = _first_call_text(scripted.calls, last_at)
    assert note.count("## Earlier message explained") == 1                    # the history's, no new one
    assert fifth[-1]["type"] == "done" and not [e for e in fifth if e["type"] == "error"]
    TODO_STORE.forget(chat)


def _comparable(text: str) -> str:
    """A prompt with what differs between two runs blanked out (clock, ids)."""
    return re.sub(r"[0-9a-f]{8,}|\d", "0", text)


def test_off_means_no_note_and_byte_identical_prompts(services, tmp_path, monkeypatch):
    from engine.agents.intent import stray_turn

    monkeypatch.setenv("HOME", str(tmp_path))
    prompts = {}
    for case in ("on", "off", "absent"):
        services.settings.agent.stray_message_check = case == "on"
        if case == "absent":                                    # the feature not there at all
            services.settings.agent.stray_message_check = True
            monkeypatch.setattr(stray_turn, "for_turn", lambda *args, **kwargs: "")
        scripted = offline(services, [[final_chunk("Ok.")], [final_chunk("Ok.")]], _tools(services))
        runner = ChatRunner(services)
        first = _turn(runner, None, "Ciao, lavoriamo sul parser")
        _turn(runner, first[0]["conversation"]["id"], "rename PARSER_V2")
        prompts[case] = _comparable(_first_call_text(scripted.calls, 1))
    assert "## Message that may be a mistake" in prompts["on"]
    assert prompts["off"] == prompts["absent"]


def test_an_autonomous_turn_never_gets_the_note(services, tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    scripted = offline(services, [[final_chunk("Ok.")], [final_chunk("Ok.")]], _tools(services))
    runner = ChatRunner(services)
    first = _turn(runner, None, "Ciao, lavoriamo sul parser", autonomous=True)
    _turn(runner, first[0]["conversation"]["id"], "compact", autonomous=True)
    assert "## Message that may be a mistake" not in _first_call_text(scripted.calls, 1)


def test_the_stray_question_is_the_tasks_one_question(services, tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    offline(services, [[final_chunk("Ok.")], [call_chunk("ask_user", ASK)], [final_chunk("Ok.")]], _tools(services))
    runner = ChatRunner(services)
    first = _turn(runner, None, "Ciao, lavoriamo sul parser")
    chat = first[0]["conversation"]["id"]
    _turn(runner, chat, "compact")
    state = runner.task_store.state(runner.task_store.runs(chat)[-1]["id"])
    assert state["stray"]["stage"] == "asked" and state["stray"]["kind"] == "command"
    assert (state.get("intent") or {}).get("clarify") != "ask"     # the Intent Contract never asks a second question
