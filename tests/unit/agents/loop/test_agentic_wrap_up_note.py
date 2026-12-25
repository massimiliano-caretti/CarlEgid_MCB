"""
Wrap-up note near the end of a turn (agent.wrap_up_note, engine/agents/loop/turn_notices.py):
  - the note text, the step and time thresholds (only a caller's real time budget counts, not the soft default);
  - ChatRunner, multi-turn: with the setting on, one note in the last steps of the step limit, appended after the
    last message (every request of the turn extends the previous one: the stable prefix is byte-identical), and again
    in the next turn; with it off, the requests are byte-identical to a loop without the notices at all.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from engine.agents.loop import turn_notices
from engine.agents.loop.turn_notices import TurnNoticesMixin, wrap_up_note

PATTERNS = ("def", "return", "import", "average", "values", "sum", "len", "assert")


def test_note_text():
    note = wrap_up_note(3, 30, None, coding=True)
    assert note.startswith("[Turn budget] 3 steps left of 30. Wrap up now:") and "run the tests" in note
    assert "1 step left of 12" in wrap_up_note(1, 12, None, coding=False)
    timed = wrap_up_note(9, 30, 61.4, coding=False)
    assert "about 61 s of the time budget left" in timed and "steps left" not in timed and "give your answer" in timed


class FakeLoop(TurnNoticesMixin):
    def __init__(self, max_steps=10, budget=None, wrap_up=True, budgeted=False):
        self._services = SimpleNamespace(settings=SimpleNamespace(agent=SimpleNamespace(
            wrap_up_note=wrap_up, background_exit_notes=False, wrap_up_note_budgeted=budgeted)))
        self._config = SimpleNamespace(max_steps=max_steps, coding=True)
        self._wrap_up_noted = False
        self._wrap_up_time_noted = False
        self.strategy_budget = budget
        self.notes: list[str] = []
        self._trace = SimpleNamespace(event=lambda *a, **k: None)

    def add_note(self, text):
        self.notes.append(text)


def budget(source, total, left):
    return SimpleNamespace(budget_source=source, budget_s=total, remaining=lambda: left)


# --------------------------------------------------------------------------- #
# Budgeted turns (agent.wrap_up_note_budgeted): the notes with the global switch off
# --------------------------------------------------------------------------- #

def test_budgeted_turn_gets_the_time_note_and_the_step_note_once_each():
    loop = FakeLoop(max_steps=10, wrap_up=False, budgeted=True, budget=budget("request", 1000, 150))   # 15% left
    for step in range(10):
        loop._turn_notices(step)
    assert len(loop.notes) == 2
    assert loop.notes[0] == wrap_up_note(10, 10, 150, coding=True) and "steps left" not in loop.notes[0]   # step 0
    assert loop.notes[1] == wrap_up_note(3, 10, None, coding=True)                                         # 3 steps left
    left = [800.0]                                                     # the time runs out right at the 3-steps mark
    together = FakeLoop(max_steps=10, wrap_up=False, budgeted=True,
                        budget=SimpleNamespace(budget_source="request", budget_s=1000, remaining=lambda: left[0]))
    for step in range(7):
        together._turn_notices(step)
    assert together.notes == []
    left[0] = 150.0
    together._turn_notices(7)                                          # both due at once: one note with both facts
    assert together.notes == [wrap_up_note(3, 10, 150, coding=True)]
    together._turn_notices(8)
    together._turn_notices(9)
    assert len(together.notes) == 1


def test_budgeted_notes_need_a_real_budget_and_the_switch():
    no_budget = FakeLoop(max_steps=10, wrap_up=False, budgeted=True)
    soft = FakeLoop(max_steps=10, wrap_up=False, budgeted=True, budget=budget("soft", 1000, 10))
    off = FakeLoop(max_steps=10, wrap_up=False, budgeted=False, budget=budget("request", 1000, 10))
    for step in range(10):
        no_budget._turn_notices(step)
        soft._turn_notices(step)
        off._turn_notices(step)
    assert no_budget.notes == [] and soft.notes == [] and off.notes == []       # byte-identical to a loop without notices
    on = FakeLoop(max_steps=10, wrap_up=True, budget=budget("request", 1000, 10))   # the global switch: both notes too
    for step in range(10):
        on._turn_notices(step)
    assert len(on.notes) == 2 and "about 10 s" in on.notes[0] and on.notes[1].startswith("[Turn budget] 3 steps left")


def test_step_threshold_once_per_run():
    loop = FakeLoop(max_steps=10)
    for step in range(10):
        loop._turn_notices(step)
    assert loop.notes == [wrap_up_note(3, 10, None, coding=True)]          # at step index 7, once


def test_short_step_limits_and_off_add_nothing():
    short = FakeLoop(max_steps=turn_notices.MIN_STEP_LIMIT - 1)
    off = FakeLoop(wrap_up=False, budget=budget("request", 100, 1))
    for step in range(9):
        short._turn_notices(step)
        off._turn_notices(step)
    assert short.notes == [] and off.notes == []


def test_time_threshold_only_for_a_real_budget():
    timed = FakeLoop(max_steps=50, budget=budget("request", 1000, 150))       # 15% left
    timed._turn_notices(2)
    assert len(timed.notes) == 1 and "about 150 s of the time budget left" in timed.notes[0]
    early = FakeLoop(max_steps=50, budget=budget("request", 1000, 500))
    soft = FakeLoop(max_steps=50, budget=budget("soft", 1000, 10))             # the default budget is no deadline
    early._turn_notices(2)
    soft._turn_notices(2)
    assert early.notes == [] and soft.notes == []


# --------------------------------------------------------------------------- #
# ChatRunner, multi-turn
# --------------------------------------------------------------------------- #

def setup(services, tmp_path, wrap_up):
    from tests.unit.agents.chat.test_workflow_examples import make_project, runner_with_small_model

    project = make_project(tmp_path)
    runner, fake, _ = runner_with_small_model(services, project, enabled=False)
    services.settings.agent.max_steps = 10
    services.settings.agent.coding_max_steps = 10
    services.settings.agent.wrap_up_note = wrap_up
    return project, runner, fake


def turn(services, runner, fake, conversation, message):
    from engine.agents.chat.runner import ChatTurnRequest
    from tests.unit.agents.strategy.test_requirements_attempts import drain
    from tests.unit.agents.chat.test_workflow_examples import MODEL, call

    fake.scripts = [call("search_code", pattern=p) for p in PATTERNS[:7]] + [
        {"message": {"content": "Here is the summary."}, "done": True}]
    start = len(fake.calls)
    asyncio.run(drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation["id"], message=message,
                                                         model=MODEL, language="en", verification="off"))))
    return fake.calls[start:]


def chat(services, project):
    from tests.unit.agents.chat.test_workflow_examples import MODEL

    conversation = services.conversations.create_conversation(model=MODEL)
    services.conversations.update_conversation(conversation["id"], code_folder=str(project))
    services.permissions.set_full_access(conversation["id"], True)
    return conversation


def notes_in(calls):
    return [str(m.get("content")) for messages in calls for m in messages
            if str(m.get("content") or "").startswith("[Turn budget]")]


def test_chat_turns_get_one_note_and_keep_the_prefix(services, tmp_path):
    project, runner, fake = setup(services, tmp_path, wrap_up=True)
    conversation = chat(services, project)
    for message in ("Summarise what the code of this project does", "Now summarise the tests of this project"):
        calls = turn(services, runner, fake, conversation, message)
        assert len(calls) >= 8
        notes = set(notes_in(calls))                                  # one note, kept in every later request
        assert len(notes) == 1 and notes.pop().startswith("[Turn budget] 3 steps left of 10. Wrap up now:")
        earlier = len(notes_in(calls[:1]))                            # the past turn's, still in the cached prefix
        noted = [len(notes_in([messages])) - earlier for messages in calls]
        assert noted == [0] * 7 + [1] * (len(calls) - 7)              # this turn's: before the 8th call, 3 steps left
        assert str(calls[7][-1].get("content")).startswith("[Turn budget]")   # appended after the last message
        for before, after in zip(calls, calls[1:]):                   # each request extends the previous one
            assert after[:len(before)] == before


def test_chat_off_is_byte_identical(services, tmp_path, monkeypatch, frozen_clock):
    from tests.unit.memory.test_coding_agent_skills import stable
    from tests.unit.agents.chat.test_workflow_examples import system_text

    project, runner, fake = setup(services, tmp_path, wrap_up=False)
    services.settings.agent.background_exit_notes = False             # on by default: every notice off here
    off_chat = chat(services, project)
    off = turn(services, runner, fake, off_chat, "Summarise what the code of this project does")
    assert notes_in(off) == []
    monkeypatch.setattr(TurnNoticesMixin, "_turn_notices", lambda self, step: None)   # the loop without notices
    plain_chat = chat(services, project)
    plain = turn(services, runner, fake, plain_chat, "Summarise what the code of this project does")
    ids = (off_chat["id"], plain_chat["id"])
    assert [stable(system_text(m), *ids) for m in off] == [stable(system_text(m), *ids) for m in plain]


def test_chat_budgeted_turn_gets_the_time_note_with_the_global_switch_off(services, tmp_path, monkeypatch):
    from engine.agents.chat.runner import ChatTurnRequest
    from engine.agents.strategy import strategy_budget
    from tests.unit.agents.strategy.test_requirements_attempts import drain
    from tests.unit.agents.chat.test_workflow_examples import MODEL, call

    project, runner, fake = setup(services, tmp_path, wrap_up=False)
    monkeypatch.setattr(strategy_budget.TurnBudget, "remaining", lambda self: 0.1 * self.budget_s)   # 10% left

    def budgeted_turn(conversation, message, time_budget_s):
        fake.scripts = [call("search_code", pattern=p) for p in PATTERNS[:3]] + [
            {"message": {"content": "Here is the summary."}, "done": True}]
        start = len(fake.calls)
        asyncio.run(drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation["id"], message=message,
                                                             model=MODEL, language="en", verification="off",
                                                             time_budget_s=time_budget_s))))
        return fake.calls[start:]

    conversation = chat(services, project)
    calls = budgeted_turn(conversation, "Summarise what the code of this project does", 1000)
    assert len(calls) == 4
    notes = set(notes_in(calls))
    assert len(notes) == 1 and "about 100 s of the time budget left" in notes.pop()   # one note, kept in every request
    assert all(notes_in([messages]) for messages in calls)                            # from the first request on
    for before, after in zip(calls, calls[1:]):
        assert after[:len(before)] == before
    plain = budgeted_turn(conversation, "Now summarise the tests of this project", None)   # no budget: no new note
    assert all("about 100 s" in n for n in notes_in(plain)) and len(set(notes_in(plain))) <= 1   # only turn 1's note
    services.settings.agent.wrap_up_note_budgeted = False
    off = budgeted_turn(chat(services, project), "Summarise what the code of this project does", 1000)
    assert notes_in(off) == []


# --------------------------------------------------------------------------- #
# Chat turns (live 2026-10-31): 15 searches for trains ended in the bare step-limit notice
# --------------------------------------------------------------------------- #

def chat_loop(answer="I treni partono alle 12:30."):
    loop = FakeLoop(wrap_up=False)
    loop._config.coding, loop._config.stream_to_user = False, True
    asked = []

    async def side_query(request, tokens=600, with_tools=True):
        asked.append(with_tools)
        return answer

    loop.side_query = side_query
    return loop, asked


def test_a_chat_turn_sees_its_limit_and_is_told_once_to_stop_searching():
    loop, _ = chat_loop()
    loop._turn_notices(7)
    assert any("Wrap up now" in note and "give your answer" in note for note in loop.notes)
    call = {"name": "web_search"}
    for _ in range(6):
        loop._note_repeated_searches([call])
    assert sum("web searches" in note for note in loop.notes) == 1


def test_at_the_limit_a_chat_turn_answers_and_a_coding_turn_reports_without_tools():
    loop, asked = chat_loop()
    assert asyncio.run(loop._closing_answer()) == "I treni partono alle 12:30." and asked == [False]
    loop._config.coding = True                 # live 2026-11-06: never the bare notice, the honest report
    requests = []

    async def side_query(request, tokens=600, with_tools=True):
        requests.append(request)
        asked.append(with_tools)
        return "Fatto: ... Non fatto: ..."
    loop.side_query = side_query
    assert asyncio.run(loop._closing_answer()) == "Fatto: ... Non fatto: ..." and asked == [False, False]
    assert "NOT finished" in requests[0] and "Facts of the turn" in requests[0]
