"""
The todo board lives in memory: after a restart the work was said to be finished with 6 of a spec's 11
steps still pending in the last recorded list. The open items of the chat's latest recorded list
come back at the next turn, and the facts given to a question about the work name them.
"""
from __future__ import annotations

import time
from datetime import datetime, timezone
from types import SimpleNamespace

from engine.agents.review.todos import RESTORE_MAX_AGE_S, TODO_STORE, TodoItem, restore_from_runs
from engine.coding.turn.work_question import facts_note

CHAT = "todos-after-restart"
NOW = time.time()


def iso(seconds_ago: float) -> str:
    return datetime.fromtimestamp(NOW - seconds_ago, tz=timezone.utc).isoformat()


class Store:
    def __init__(self, runs, states):
        self._runs, self._states = runs, states

    def runs(self, conversation_id):
        return list(self._runs)

    def state(self, run_id):
        return self._states.get(run_id, {})


SPEC = [{"id": "5", "text": "Engine", "status": "done"}, {"id": "6", "text": "Write cli/main.py", "status": "pending"},
        {"id": "7", "text": "Write the web GUI", "status": "pending"}]


def store_with(spec_age: float = 3600) -> Store:
    return Store([{"id": "old", "coding": 1, "status": "finished", "started_at": iso(spec_age)},
                  {"id": "after", "coding": 1, "status": "finished", "started_at": iso(60)}],   # after the restart
                 {"old": {"todos": SPEC}, "after": {"closing_facts": ["- Tests: never run in this turn"]}})


def test_the_open_items_come_back_and_the_answer_is_told_what_is_not_done():
    TODO_STORE.forget(CHAT)
    store = store_with()
    assert restore_from_runs(store, CHAT, now=NOW)
    assert [i.id for i in TODO_STORE.unfinished(CHAT)] == ["6", "7"] and TODO_STORE.board(CHAT).carried
    note = facts_note(SimpleNamespace(task_store=store), CHAT)
    assert "2 item(s) NOT done: 6: Write cli/main.py; 7: Write the web GUI" in note
    assert not restore_from_runs(store, CHAT, now=NOW)                 # a board already there is kept
    TODO_STORE.begin_turn(CHAT)
    assert "6: Write cli/main.py" in TODO_STORE.take_reminder(CHAT, worked=True)   # a turn that works is reminded
    TODO_STORE.forget(CHAT)


def test_an_old_or_finished_list_does_not_come_back():
    TODO_STORE.forget(CHAT)
    assert not restore_from_runs(store_with(spec_age=RESTORE_MAX_AGE_S + 60), CHAT, now=NOW)
    done = Store([{"id": "r", "started_at": iso(60)}], {"r": {"todos": [{"id": "1", "text": "x", "status": "done"}]}})
    assert not restore_from_runs(done, CHAT, now=NOW) and not TODO_STORE.board(CHAT).items
    assert not restore_from_runs(None, CHAT)


def test_the_facts_without_open_items_are_unchanged():
    TODO_STORE.forget(CHAT)
    store = Store([{"id": "r", "coding": 1, "status": "finished"}], {"r": {"closing_facts": ["- Tests: ALL PASSED"]}})
    assert facts_note(SimpleNamespace(task_store=store), CHAT) == ""   # finished and green: no note, as before
    TODO_STORE.update(CHAT, [TodoItem("2", "README")])
    assert "1 item(s) NOT done: 2: README" in facts_note(SimpleNamespace(task_store=store), CHAT)
    TODO_STORE.forget(CHAT)


LIST_OR_LAUNCH = ("se è pronto avvia il programma, se no fammi vedere qui la lista dei lavori ancora aperti prima di "
                  "avviarlo")


def test_a_request_to_see_what_is_left_gets_the_list_asked_not_go_on():
    # "go on ... a plan or report alone is not [fine]" sent the model to write code, no list shown
    from engine.coding.turn.work_question import GO_ON_NOTE, asks_to_see
    TODO_STORE.forget(CHAT)
    store = store_with()
    restore_from_runs(store, CHAT, now=NOW)
    services = SimpleNamespace(task_store=store)
    shown = facts_note(services, CHAT, act=True, request=LIST_OR_LAUNCH)
    assert "asks to SEE what is left" in shown and "write the list of what is NOT done in your answer" in shown
    assert "6: Write cli/main.py" in shown and "a plan or report alone is not" not in shown
    go_on = facts_note(services, CHAT, act=True, request="continua")
    assert go_on.endswith(GO_ON_NOTE.split("{facts}\n")[1]) and "asks to SEE" not in go_on
    assert facts_note(services, CHAT, act=True) == go_on                  # no request text: as before
    for text in ("mostrami cosa manca", "show me the todo list", "fammi vedere l'elenco delle cose da fare"):
        assert asks_to_see(text), text
    for text in ("continua", "fai un riepilogo e poi vai avanti fino alla fine", "lancia l'applicazione",
                 "fammi un test per il contatore", "dimmi quante righe ha il file principale"):
        assert not asks_to_see(text), text
    TODO_STORE.forget(CHAT)
