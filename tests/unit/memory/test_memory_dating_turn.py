"""
EV-4 (EV26-08) through the real paths: a ChatRunner turn with a scripted model and memory.dated_memory on.

  - a memory whose text changed: a current question gets the new fact only; "where did I work in May?" gets the new
    one AND what the memory said in May, with its period and the day it was stated
  - a memory past the day it holds until is left out of the turn's memories and of the index, and kept in the panel
    (the memory list, marked expired)
  - the switch off: the model sees the memories exactly as before (the expired one, no earlier text, no "as of")
  - a normal turn (recent facts, no limits, no past period) sees the same context with the switch on and off: the
    context added is measured, 0 tokens
"""

from __future__ import annotations

import asyncio
import re
from datetime import date, timedelta

from engine.agents.chat.runner import ChatRunner, ChatTurnRequest
from engine.api.routes.knowledge.memory import _with_review_state
from engine.llm.catalogue.model_registry import ModelInfo
from engine.llm.context.context_builder import estimate_text_tokens
from engine.memory import memory_dating
from tests.unit.llm.context.test_turn_prefix_extension import MODEL, RecordingModel, drain, offline, text_chunk


def _sql(services, sql, params=()):
    with services.long_term_memory.database.transaction() as conn:
        conn.execute(sql, params)


def _recalling_all(services):
    async def search(query, top_k=6, min_similarity=0.0, user_id=None, mark_used=True):
        return services.long_term_memory.list_all(user_id)
    services.long_term_memory.search = search


def _switch(services, on: bool):
    services.settings.memory.dated_memory = on
    services.long_term_memory.dated = on                  # the container's flag for the index


def _turns(services, *texts) -> list[str]:
    """What the model saw at the first step of each turn (system prompt and messages), one chat per call."""
    recorder = RecordingModel([text_chunk("Answer.") for _ in texts])
    offline(services, ModelInfo(name=MODEL, capabilities=["tools"], context_length=65536), recorder, num_ctx=32768)
    _recalling_all(services)                              # after offline(), which empties the search
    runner = ChatRunner(services)
    cid = services.conversations.create_conversation()["id"]
    seen = []
    for text in texts:
        start = len(recorder.requests)
        events = asyncio.run(drain(runner.stream_turn(ChatTurnRequest(conversation_id=cid, message=text, model=MODEL,
                                                                      language="en", verification="off"))))
        assert events[-1]["type"] == "done" and not [e for e in events if e["type"] == "error"]
        step = [r for r in recorder.requests[start:] if r["kind"] == "step"][0]
        seen.append("\n".join(str(message.get("content")) for message in step["messages"]))
    return seen


def _changed_job(services) -> str:
    """A job memory that said Acme until mid-June of the last past May's year and Globex since: the words of May."""
    today = date.today()
    first, last, words = (memory_dating.past_period("in May", today)
                          or memory_dating.past_period(f"in May {today.year - 1}", today))
    store = services.long_term_memory
    memory = asyncio.run(store.save("The user works at Acme.", "Where the user works", "user", name="job"))
    asyncio.run(store.save("The user works at Globex.", "Where the user works", "user", name="job"))
    stated, changed = first - timedelta(days=40), last + timedelta(days=15)
    _sql(services, "UPDATE memory_versions SET created_at = ?, as_of = ? WHERE memory_id = ? AND version = 1",
         (f"{stated.isoformat()}T09:00:00", stated.isoformat(), memory["id"]))
    _sql(services, "UPDATE memory_versions SET created_at = ?, as_of = ? WHERE memory_id = ? AND version = 2",
         (f"{changed.isoformat()}T09:00:00", changed.isoformat(), memory["id"]))
    _sql(services, "UPDATE memories SET as_of = ? WHERE id = ?", (date.today().isoformat(), memory["id"]))
    return words


def test_a_current_question_gets_the_new_fact_and_a_dated_one_the_old(services):
    words = _changed_job(services)
    _switch(services, True)
    now, then = _turns(services, "Where do I work?", f"Where did I work in {words.split()[0]}?")
    assert "The user works at Globex." in now and "Acme" not in now
    assert "The user works at Globex." in then
    assert f"(In {words} this memory said, as of " in then and ": The user works at Acme.)" in then


def test_an_expired_fact_is_left_out_of_the_context_and_kept_in_the_panel(services):
    store = services.long_term_memory
    asyncio.run(store.save("The user is staying in Lisbon.", "Staying in Lisbon", "project", name="lisbon-stay"))
    asyncio.run(store.save("The user plays the cello.", "Plays the cello", "user", name="cello"))
    yesterday = (date.today() - timedelta(days=1)).isoformat()
    _sql(services, "UPDATE memories SET valid_until = ? WHERE name = 'lisbon-stay'", (yesterday,))
    _switch(services, True)
    seen = _turns(services, "Where am I staying, and what do I play?")[0]
    assert "Lisbon" not in seen and "The user plays the cello." in seen           # neither the memories nor the index
    panel = {m["name"]: _with_review_state(m) for m in store.list_all(None)}
    assert panel["lisbon-stay"]["expired"] is True and panel["lisbon-stay"]["valid_until"] == yesterday
    assert panel["cello"]["expired"] is False
    _switch(services, False)                                                       # off: as before
    seen = _turns(services, "Where am I staying, and what do I play?")[0]
    assert "The user is staying in Lisbon." in seen and "lisbon-stay" in seen


def test_the_switch_off_shows_no_earlier_text_and_no_as_of(services):
    words = _changed_job(services)
    _sql(services, "UPDATE memories SET as_of = '2020-01-01'")
    _switch(services, False)
    seen = _turns(services, f"Where did I work in {words.split()[0]}?")[0]
    assert "The user works at Globex." in seen and "Acme" not in seen and "as of" not in seen
    _switch(services, True)
    seen = _turns(services, f"Where did I work in {words.split()[0]}?")[0]
    assert "as of 2020-01-01" in seen and "Acme" in seen


def test_a_normal_turn_sees_the_same_context_with_the_switch_on(services):
    store = services.long_term_memory
    for name, text in (("cello", "The user plays the cello."), ("city", "The user lives in Turin."),
                       ("tea", "The user prefers green tea.")):
        asyncio.run(store.save(text, text.replace("The user ", "").rstrip("."), "user", name=name))
    _switch(services, False)
    off = _turns(services, "What should I drink while I practise?")[0]
    _switch(services, True)
    on = _turns(services, "What should I drink while I practise?")[0]
    same = [re.sub(r"[0-9a-f]{32}|\d\d:\d\d", "-", text) for text in (off, on)]   # the chat's folder, the clock
    assert same[0] == same[1] and "The user prefers green tea." in on
    assert estimate_text_tokens(on) - estimate_text_tokens(off) == 0
