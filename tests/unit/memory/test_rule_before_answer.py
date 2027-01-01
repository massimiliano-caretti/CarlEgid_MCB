"""
A rule recognised before the answer (engine/memory/correction_learner/early.py):

  - through the real ChatRunner (two turns): "from now on..." is saved and shown ("Learned") BEFORE the answer, the
    model's first request carries the "Rule saved just now" note with the rule, the after-turn rewrite updates that
    same memory (one rule, one notice), and the next turn has no note;
  - a rule the answer already confirmed is not dropped when the background step judges it a one-off;
  - "remember that..." asks the model to judge (only when it has remember); a question or a plain message: no note;
  - the memory index keeps every rule even after many newer facts; coding turns without personal context still
    receive the rules (and only them).
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from engine.memory import correction_learner as cl
from engine.memory.correction_learner import early
from tests.unit.security.permissions.test_guard_and_learning import MODEL, drain, offline_embeddings, offline_runner

RULE = {"durable": True, "rule": "Write code comments in English.", "why": "The user asked for it.",
        "how_to_apply": "Every time you write code.", "scope": "user"}


def _system_text(messages: list[dict]) -> str:
    return "\n".join(m["content"] for m in messages if isinstance(m.get("content"), str))


def test_the_rule_is_saved_before_the_answer_and_named_in_its_note(services):
    from engine.agents.chat.runner import ChatTurnRequest

    runner, prompts, _ = offline_runner(services, RULE)

    async def scenario():
        first = await drain(runner.stream_turn(ChatTurnRequest(
            conversation_id=None, message="From now on, comments in English please.", model=MODEL)))
        await asyncio.gather(*list(runner._background), return_exceptions=True)
        chat = first[0]["conversation"]["id"]
        asked = len(prompts)
        second = await drain(runner.stream_turn(ChatTurnRequest(conversation_id=chat, message="Now add a docstring.",
                                                                model=MODEL)))
        await asyncio.gather(*list(runner._background), return_exceptions=True)
        return first, second, asked

    first, second, asked = asyncio.run(scenario())
    types = [event["type"] for event in first]
    notices = [event for event in first if event["type"] == "memory_learned"]
    assert len(notices) == 1 and "comments in english" in notices[0]["rule"].lower()
    assert types.index("memory_learned") < types.index("done")
    note = _system_text(prompts[0])
    assert "Rule saved just now" in note and "Comments in English please." in note
    assert first[-1]["type"] == "done" and second[-1]["type"] == "done"
    assert _system_text(prompts[asked]).count("Rule saved just now") == 1              # the history's, no new note
    (rule,) = [m for m in services.long_term_memory.list_all(None) if m["type"] == "feedback"]
    assert rule["id"] == notices[0]["memory_id"] and rule["description"] == "Write code comments in English."
    assert not [event for event in second if event["type"] in ("error", "memory_learned")]


def test_a_confirmed_rule_is_not_dropped_by_the_background_step(services):
    offline_embeddings(services)
    learner = cl.CorrectionLearner(services)
    events, jobs = [], []

    async def emit(event):
        events.append(event)

    async def scenario():
        conversation = services.conversations.create_conversation(user_id=None)
        text = "From now on, answer in one sentence."
        services.conversations.add_message(conversation["id"], "user", text)
        note = await learner.before_turn(conversation["id"], text, emit, None, can_remember=True)
        services.conversations.add_message(conversation["id"], "assistant", "Ok, I'm saving this as a rule.")
        await learner.after_turn(conversation["id"], text, "Ok.", emit, None, None, None, "", jobs.append)
        job = jobs[0].cr_frame.f_locals["job"]
        await learner._apply(job, {"durable": False})
        return note, job

    note, job = asyncio.run(scenario())
    assert note.startswith("## Rule saved just now") and job.acknowledged
    assert [event.type for event in events] == [cl.EVENT_TYPE]                       # one notice, before the answer
    assert [m["description"] for m in services.long_term_memory.list_all(None) if m["type"] == "feedback"] == [
        "Answer in one sentence."]
    for pending in jobs:
        pending.close()


def test_remember_that_asks_the_model_to_judge():
    learner = SimpleNamespace(early={}, services=None)

    async def emit(event):
        raise AssertionError("nothing is saved for a message that needs judgement")

    def note(text, can_remember=True):
        return asyncio.run(early.before_answer(learner, "c1", text, emit, None, can_remember))

    assert note("Remember that I use pytest for tests.").startswith("## Something to remember?")
    assert note("Remember that I use pytest for tests.", can_remember=False) == ""
    assert note("From now on should I use tabs?") == ""                               # a question: not a rule
    assert note("Add a docstring to main.py.") == ""
    assert learner.early == {}


def test_the_index_keeps_every_rule_after_many_newer_facts(services):
    from engine.memory.long_term_memory import INDEX_MAX_ENTRIES

    offline_embeddings(services)
    memory = services.long_term_memory

    async def scenario():
        await memory.save("Never push to main.", "Never push to main.", memory_type="feedback", name="no-main")
        for number in range(INDEX_MAX_ENTRIES + 5):
            await memory.save(f"fact {number}", f"fact {number}", memory_type="user", name=f"fact-{number}")

    asyncio.run(scenario())
    lines = memory.index_text(None).splitlines()
    assert lines[0] == "- [feedback] no-main - Never push to main."                   # oldest, still there, first
    assert len(lines) == INDEX_MAX_ENTRIES + 1 and "fact-0 " not in "\n".join(lines)


def test_coding_turns_without_personal_context_keep_only_the_rules():
    from engine.agents.prompts.user_section import working_rules

    index = "- [user] name - The user is called Max\n- [feedback] no-main - Never push to main.\n- [project] p - X"
    assert working_rules(index) == "- [feedback] no-main - Never push to main."
    assert working_rules("- [user] name - Max") == ""
