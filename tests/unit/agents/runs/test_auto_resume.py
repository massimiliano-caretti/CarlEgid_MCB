"""
A message cut by a restart is answered at the next start, unasked (engine/agents/runs/auto_resume.py; the owner's
"buongiorno MainProfile! come stai? dormito bene?" of 2026-11-07 07:35, cut by a deploy, waited six hours for "Continua").
"""

from __future__ import annotations

import asyncio

from engine.agents.runs import auto_resume
from tests.unit.agents.runs.test_crash_resume import MODEL, ChatTurnRequest, journal_rows, offline, read_until, restart
from engine.agents.chat.runner import ChatRunner


def _cut_before_any_tool(services, message: str):
    """A turn whose model never answers (the engine stops while it thinks): nothing was done yet."""
    async def never():
        await asyncio.Event().wait()
    offline(services, [[{"message": {"content": "Sto "}}, never]])
    runner = ChatRunner(services)

    async def scenario():
        stream = runner.stream_turn(ChatTurnRequest(conversation_id=None, message=message, model=MODEL,
                                                    effort="fast", language="it"))
        events = await read_until(stream, "token")
        return events[0]["conversation"]["id"]

    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(scenario())
    finally:
        loop.close()


def test_a_greeting_cut_by_a_restart_is_answered_at_the_next_start(services, isolated_settings):
    conversation_id = _cut_before_any_tool(services, "buongiorno MainProfile! come stai?")
    services2, runner2, recovered = restart(isolated_settings)
    rows = auto_resume.candidates(runner2.journal, services2.conversations, recovered)
    assert [row["conversation_id"] for row in rows] == [conversation_id]
    offline(services2, [[{"message": {"content": "Buongiorno! Sono un po' stanca, ma contenta di sentirti."},
                         "done": True}]])
    asyncio.run(auto_resume.answer_later(services2, runner2, rows, delay=0))
    answers = [m["content"] for m in services2.conversations.list_messages(conversation_id) if m["role"] == "assistant"]
    assert "contenta di sentirti" in answers[-1]
    assert journal_rows(services2) == []                       # answered: no [Continue] card left


def test_never_a_turn_that_acted_an_old_one_a_long_brief_or_one_written_over(services, isolated_settings):
    conversation_id = _cut_before_any_tool(services, "ciao!")
    services2, runner2, recovered = restart(isolated_settings)
    row = runner2.journal._turn_row(conversation_id)
    assert row is not None
    now = auto_resume._epoch(row["interrupted_at"] or row["updated_at"])
    assert auto_resume.candidates(runner2.journal, services2.conversations, recovered, now + 60)
    assert not auto_resume.candidates(runner2.journal, services2.conversations, recovered,
                                      now + auto_resume.RECENT_S + 1)                    # cut too long ago
    assert not auto_resume.candidates(runner2.journal, services2.conversations,
                                      [{**recovered[0], "kind": "job"}], now)              # a job: its own card
    with services2.database.transaction() as conn:
        conn.execute("UPDATE turn_journal SET last_tool = '{\"name\": \"write_file\"}' WHERE id = ?", (conversation_id,))
    assert not auto_resume.candidates(runner2.journal, services2.conversations, recovered, now)   # it had acted
    with services2.database.transaction() as conn:
        conn.execute("UPDATE turn_journal SET last_tool = NULL, request_text = ? WHERE id = ?",
                     ("x" * (auto_resume.MAX_REQUEST_CHARS + 1), conversation_id))
    assert not auto_resume.candidates(runner2.journal, services2.conversations, recovered, now)   # a long brief
    with services2.database.transaction() as conn:
        conn.execute("UPDATE turn_journal SET request_text = 'ciao!' WHERE id = ?", (conversation_id,))
    services2.conversations.add_message(conversation_id, "user", "ci sei?")
    assert not auto_resume.candidates(runner2.journal, services2.conversations, recovered, now)   # written over


def test_an_old_rows_person_talk_mark_changes_nothing(services, isolated_settings):
    """A journal row written by an older version may carry "person_talk": it waits RECENT_S like any other."""
    conversation_id = _cut_before_any_tool(services, "parlami di te")
    services2, runner2, recovered = restart(isolated_settings)
    with services2.database.transaction() as conn:
        conn.execute("UPDATE turn_journal SET options = '{\"person_talk\": true}' WHERE id = ?", (conversation_id,))
    row = runner2.journal._turn_row(conversation_id)
    cut = auto_resume._epoch(row["interrupted_at"] or row["updated_at"])
    assert auto_resume.candidates(runner2.journal, services2.conversations, recovered, cut + 60)
    assert not auto_resume.candidates(runner2.journal, services2.conversations, recovered, cut + 3 * 3600)
