"""
A coding turn whose tests pass but whose todo list still has open items is not done (live 2026-11-20: the
"the work is done" note came with 6 of a spec's 11 steps pending and the model answered "the project is ready");
and a turn that worked on the project with a list carried over from an earlier turn gets the end-of-turn reminder.
"""
from __future__ import annotations

from types import SimpleNamespace

from engine.agents.loop import finish_rules as fr
from engine.agents.review.todos import TODO_STORE, TodoItem
from tests.unit.agents.loop.test_finish_rules import FakeLoop

CHAT = "green-open-todos"


def green_loop(conversation_id: str) -> FakeLoop:
    loop = FakeLoop(limit=4)
    loop.attempts = SimpleNamespace(flag_stuck=lambda: None)
    loop._services.settings.agent.finish_when_green = True
    loop._config = SimpleNamespace(coding=True)
    loop._ctx = SimpleNamespace(conversation_id=conversation_id)
    loop.modified_files, loop.last_test_ok = {"face_tag/engine/types.py"}, True
    return loop


def stall(loop: FakeLoop) -> None:
    for target in ("", "tests/a.py", "tests/b.py"):
        loop.step(("run_tests", {"target": target} if target else {}))
        loop._check_stuck()


def test_open_items_turn_the_done_note_into_a_next_item_note():
    TODO_STORE.forget(CHAT)
    TODO_STORE.update(CHAT, [TodoItem("5", "Engine", "done"), TodoItem("6", "Write cli/main.py"),
                             TodoItem("7", "Write the web GUI", "in_progress")])
    loop = green_loop(CHAT)
    stall(loop)
    assert fr.GREEN_NOTE not in loop.notes and len(loop.notes) == 1
    note = loop.notes[0]
    assert "6: Write cli/main.py" in note and "[in_progress] 7: Write the web GUI" in note and "Engine" not in note
    assert "not finished" in note
    TODO_STORE.forget(CHAT)


def test_without_open_items_the_done_note_is_unchanged():
    TODO_STORE.forget(CHAT)
    loop = green_loop(CHAT)
    stall(loop)
    assert loop.notes == [fr.GREEN_NOTE]
    TODO_STORE.update(CHAT, [TodoItem("1", "All of it", "done")])
    assert fr.green_note(loop) == fr.GREEN_NOTE
    assert fr.green_note(SimpleNamespace()) == fr.GREEN_NOTE          # no chat: as before
    TODO_STORE.forget(CHAT)


def test_a_carried_list_is_reminded_only_to_a_turn_that_worked():
    TODO_STORE.forget(CHAT)
    TODO_STORE.update(CHAT, [TodoItem("6", "Write cli/main.py")])
    TODO_STORE.begin_turn(CHAT)                                        # "continua": the list is carried, not touched
    assert TODO_STORE.take_reminder(CHAT) is None                      # a question turn: not reminded
    assert "6: Write cli/main.py" in TODO_STORE.take_reminder(CHAT, worked=True)
    assert TODO_STORE.take_reminder(CHAT, worked=True) is None         # once per turn
    TODO_STORE.forget(CHAT)


def test_the_debug_protocol_items_alone_keep_the_done_note():
    TODO_STORE.forget(CHAT)
    board = TODO_STORE.update(CHAT, [TodoItem("debug-6", "Remove the instrumentation", "in_progress")])
    board.updated_in_turn = False                                      # as debug_mode/sessions.py leaves it
    assert fr.green_note(green_loop(CHAT)) == fr.GREEN_NOTE
    TODO_STORE.forget(CHAT)
