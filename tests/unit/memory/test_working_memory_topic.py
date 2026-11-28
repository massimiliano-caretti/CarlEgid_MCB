"""The notepad of a task is left out of a turn that clearly changes topic, and only then (real turns, 2026-10-18..25)."""

import pytest

from engine.memory.working_memory import changes_topic

PLAN = "## Goal\nOrganize packing for the Oxford to Italy trip\n## Plan\n1. suitcases 2. flight 3. train to Heathrow"


@pytest.mark.parametrize("request_text", ["hai mai cantato una canzone ?", "dimmi un po che hai sognato ? hai fatto dei disegni ?",
                                          "partiamo con un discorso nuovo adesso"])
def test_a_clear_change(request_text):
    assert changes_topic(request_text, PLAN)


@pytest.mark.parametrize("request_text", ["cercale", "si cercale e dimmele", "vai avanti", "continua", "ok",
                                          "controlla il train per heathrow e il flight di domani"])
def test_no_change(request_text):
    assert not changes_topic(request_text, PLAN)


def _message(services, cid, text):
    return services.conversations.add_message(cid, "user", text)


def test_a_real_task_keeps_its_notepad_on_the_next_message_and_after_a_side_remark(services):
    cid = services.conversations.create_conversation()["id"]
    asked = _message(services, cid, "aiutami a organizzare i bagagli per l'Italia")
    with services.database.transaction() as conn:                 # stored times have a resolution of a second
        conn.execute("UPDATE messages SET created_at = '2026-10-25T10:00:00+00:00' WHERE id = ?", (asked["id"],))
    services.working_memory.set(cid, PLAN)
    with services.database.transaction() as conn:
        conn.execute("UPDATE working_memory SET updated_at = '2026-10-25T10:00:30+00:00' WHERE conversation_id = ?",
                     (cid,))
    _message(services, cid, "hai mai cantato una canzone ?")
    # the message right after the notepad was written: never a change (the same turn's task may go on)
    assert services.working_memory.active(cid, request="hai mai cantato una canzone ?") == PLAN
    _message(services, cid, "e che musica ascolti di solito ?")
    assert services.working_memory.active(cid, request="e che musica ascolti di solito ?") == ""      # left out ...
    _message(services, cid, "torniamo ai bagagli per l'Italia")
    assert services.working_memory.active(cid, request="bagagli per l'Italia, cosa manca?") == PLAN   # ... only then
    assert services.working_memory.get(cid) == PLAN                                                  # never lost


def test_a_message_in_the_notepads_own_second_belongs_to_its_turn(services):
    """A turn shorter than a second: the same stored second must not count as a message after the notepad, or the
    notepad of the next turn came and went with the clock's tick (found by test_off_sends_byte_identical_requests)."""
    cid = services.conversations.create_conversation()["id"]
    _message(services, cid, "aiutami a organizzare i bagagli per l'Italia")
    services.working_memory.set(cid, PLAN)
    with services.database.transaction() as conn:                 # the turn's request and the notepad: the same second
        conn.execute("UPDATE messages SET created_at = '2026-10-25T10:00:00+00:00' WHERE conversation_id = ?", (cid,))
        conn.execute("UPDATE working_memory SET updated_at = '2026-10-25T10:00:00+00:00' WHERE conversation_id = ?",
                     (cid,))
    _message(services, cid, "hai mai cantato una canzone ?")
    assert services.working_memory.active(cid, request="hai mai cantato una canzone ?") == PLAN


def test_the_old_goal_is_gone_after_the_stale_turns_whatever_the_message(services):
    """10-18 10:36: "cercale" (too short to say anything about the topic) answered with an old introspection Goal."""
    cid = services.conversations.create_conversation()["id"]
    services.working_memory.set(cid, "## Goal\nConduct introspection on who I truly want to be")
    for text in ("primo", "secondo", "terzo", "cercale"):
        _message(services, cid, text)
    assert services.working_memory.active(cid, request="cercale") == ""
