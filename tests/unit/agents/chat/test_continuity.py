"""
The continuity of a live conversation (engine/agents/chat/continuity.py; agent.conversation_continuity and
agent.trim_repeat_greeting, both off by default). The real case of 2026-10-16 (chat 00000000, messages 8931 and
8933, two minutes apart): both answers opened with "Ciao Alex!".

  - through the real ChatRunner with a fake model: two answers 2 minutes apart = the continuity line in the turn and
    the second greeting trimmed (delivered and saved); 3 hours apart = the greeting kept, the orientation as before;
  - the trim: multilingual greetings, the person's name, never a greeting elsewhere, never in plan / delegated
    turns; a coding turn's answer and the words before a tool call are trimmed too (2026-11-22); a person who
    greeted first is greeted back;
  - off (the default): no line, the answer untouched, the orientation byte-identical.
"""

from __future__ import annotations

import asyncio
import types
from datetime import datetime, timedelta, timezone

import pytest

from engine.agents.chat import continuity
from engine.agents.chat.runner import ChatRunner, ChatTurnRequest
from engine.agents.prompts.prompts import PromptContext, orientation_section
from engine.core.awareness.time_awareness import temporal_context
from engine.llm.catalogue.model_registry import ModelInfo
from tests.unit.llm.context.test_turn_prefix_extension import MODEL, RecordingModel, drain, offline, text_chunk

NAMES = ["Alex Example", "Alex"]
LINE_START = "- You are in the middle of a conversation (the last exchange was"


# -- through the ChatRunner ---------------------------------------------------------------------------------------

def _chat(services, answers, on=True):
    services.settings.agent.conversation_continuity = on
    services.settings.agent.trim_repeat_greeting = on
    recorder = RecordingModel([text_chunk(text) for text in answers])
    offline(services, ModelInfo(name=MODEL, capabilities=["tools"], context_length=65536), recorder, num_ctx=32768)
    return recorder, services.conversations.create_conversation()["id"], ChatRunner(services)


def _turn(runner, cid, text):
    events = asyncio.run(drain(runner.stream_turn(ChatTurnRequest(conversation_id=cid, message=text, model=MODEL,
                                                                  language="it", verification="off"))))
    assert events[-1]["type"] == "done" and not [e for e in events if e["type"] == "error"]
    return events


def _age(services, cid, delta):
    """Every message of the chat so far moves `delta` into the past (the real timestamps the module reads)."""
    moment = (datetime.now(timezone.utc) - delta).isoformat(timespec="seconds")
    with services.conversations._db.transaction() as conn:
        conn.execute("UPDATE messages SET created_at = ? WHERE conversation_id = ?", (moment, cid))
    services.conversations._cache.invalidate(cid)


def _last_step_text(recorder) -> str:
    step = recorder.of("step")[-1]
    return "\n".join(str(m.get("content")) for m in step["messages"])


def _answers(services, cid):
    return [m["content"] for m in services.conversations.list_messages(cid) if m["role"] == "assistant"]


def test_two_answers_two_minutes_apart_continue_without_a_greeting(services):
    recorder, cid, runner = _chat(services, ["Ciao! Sono qui.", "Ciao! Certo, continuo da dove eravamo."])
    _turn(runner, cid, "come va oggi?")
    assert LINE_START not in _last_step_text(recorder)               # the first exchange of the chat: nothing
    _age(services, cid, timedelta(minutes=2))
    events = _turn(runner, cid, "interessante, di cosa si tratta?")
    text = _last_step_text(recorder)
    assert "- You are in the middle of a conversation (the last exchange was 2 min ago): do not greet again, just " \
           "continue." in text
    assert text.index(LINE_START) > text.index("## Time orientation")    # the turn note, never the system prompt
    assert LINE_START not in recorder.of("step")[-1]["messages"][0]["content"]
    assert _answers(services, cid) == ["Ciao! Sono qui.", "Certo, continuo da dove eravamo."]   # saved trimmed
    assert any(e["type"] == "message_withdrawn" for e in events)                         # delivered trimmed


def test_after_three_hours_the_greeting_stays_and_the_orientation_is_as_before(services):
    recorder, cid, runner = _chat(services, ["Ciao! Sono qui.", "Ciao! Bentornato, eccomi."])
    _turn(runner, cid, "come va oggi?")
    _age(services, cid, timedelta(hours=3))
    events = _turn(runner, cid, "eccomi di nuovo, ci sei?")
    text = _last_step_text(recorder)
    assert LINE_START not in text
    assert "- The user had not written in this chat for 3 hours" in text                  # as before
    assert _answers(services, cid)[-1] == "Ciao! Bentornato, eccomi."
    assert not any(e["type"] == "message_withdrawn" for e in events)


def test_off_by_default_nothing_changes(services):
    assert services.settings.agent.conversation_continuity is False
    assert services.settings.agent.trim_repeat_greeting is False
    assert services.settings.agent.conversation_continuity_minutes == 30
    recorder, cid, runner = _chat(services, ["Ciao! Sono qui.", "Ciao! Certo."], on=False)
    _turn(runner, cid, "come va oggi?")
    _age(services, cid, timedelta(minutes=2))
    _turn(runner, cid, "di cosa si tratta?")
    assert LINE_START not in _last_step_text(recorder)
    assert _answers(services, cid) == ["Ciao! Sono qui.", "Ciao! Certo."]


def test_a_person_who_greets_first_is_greeted_back(services):
    recorder, cid, runner = _chat(services, ["Eccomi.", "Ciao! Bentornato."])
    _turn(runner, cid, "come va oggi?")
    _age(services, cid, timedelta(minutes=2))
    _turn(runner, cid, "ciao CarlEgid, sono tornato al lavoro")
    assert LINE_START not in _last_step_text(recorder)
    assert _answers(services, cid)[-1] == "Ciao! Bentornato."


# -- the parts ----------------------------------------------------------------------------------------------------

def _messages(*rows):
    base = datetime(2026, 10, 16, 12, 0, tzinfo=timezone.utc)
    return [{"role": role, "content": content, "created_at": (base + timedelta(minutes=minute)).isoformat()}
            for role, content, minute in rows]


def test_the_gap_is_measured_to_the_latest_message_of_the_person():
    # the real chat: 8932 user 12:35:46 after 8931 at 12:35:32; a slow answer does not lengthen the gap
    rows = _messages(("user", "ciao", 0), ("assistant", "Ciao!", 9), ("tool", "ok", 9), ("user", "e poi?", 11),
                     ("assistant", "Poi...", 40))
    assert continuity.gap(rows) == (120.0, "e poi?")
    assert continuity.gap(_messages(("user", "ciao", 0))) == (None, "ciao")
    assert continuity.gap([]) == (None, "")


def test_the_line_rounds_to_whole_minutes():
    assert continuity.line(20) == f"{LINE_START} 1 min ago): do not greet again, just continue."
    assert continuity.line(150) == f"{LINE_START} 2 min ago): do not greet again, just continue."


@pytest.mark.parametrize("text, expected", [
    ("Ciao Alex! Sono qui e sto bene.", "Sono qui e sto bene."),
    ('Ciao Alex! 😊 *"Glimmer"* mi dà calma.', '*"Glimmer"* mi dà calma.'),
    ("Ciao, Alex! ecco il file.", "Ecco il file."),
    ("Buongiorno Alex Example, ecco.", "Ecco."),
    ("Salve! Va bene.", "Va bene."),
    ("Hi there! Sure.", "Sure."),
    ("Hello Alex,\nhere it is.", "Here it is."),
    ("Hey 👋 sure thing.", "Sure thing."),
    ("¡Hola Alex! Claro.", "Claro."),
    ("Bonjour Alex ! Voilà.", "Voilà."),
    ("Guten Tag, Alex. Hier ist es.", "Hier ist es."),
    ("Olá! Tudo bem.", "Tudo bem."),
    ("Привет! Как дела?", "Как дела?"),
    ("你好！今天天气很好。", "今天天气很好。"),
    ("こんにちは、Alex。はい。", "はい。"),
])
def test_a_leading_greeting_is_trimmed_in_every_language(text, expected):
    assert continuity.trim(text, NAMES) == expected


@pytest.mark.parametrize("text", [
    "Hello world is the classic first program.",       # no punctuation after the greeting: a word of the sentence
    "Ok, ciao! A dopo.",                               # a greeting not at the start
    "Ciao Alex!",                              # nothing would be left
    "Ciao a tutti! Ecco.",                             # not the person's name
    "Highlights first: the plan.",
    "```\nprint('hello!')\n```",
    "Certo, continuo.",
])
def test_everything_else_stays_byte_identical(text):
    assert continuity.trim(text, NAMES) == text


def test_a_greeting_of_the_person_is_recognised():
    assert continuity.opens_with_greeting("ciao CarlEgid ho appena finito di mangiare")
    assert continuity.opens_with_greeting("Bonjour, ça va ?")
    assert not continuity.opens_with_greeting("che sensazione ti da?")
    assert not continuity.opens_with_greeting("Highlights please")


def test_the_orientation_is_byte_identical_without_the_line():
    context = PromptContext(model_name="m", model_has_vision=False, model_has_tools=True, workspace="/tmp/w",
                            computer_access=True)
    section = orientation_section(context)
    assert section.split("\n\n")[0] == "## Time orientation\n" + temporal_context(None, None)


def _loop(rows, on=True, coding=False, plan=False, depth=0, conversation="c1"):
    emitted = []

    async def emit(event):
        emitted.append(event)

    services_ns = types.SimpleNamespace(
        settings=types.SimpleNamespace(agent=types.SimpleNamespace(trim_repeat_greeting=on,
                                                                   conversation_continuity_minutes=30)),
        conversations=types.SimpleNamespace(list_messages=lambda cid: rows),
        users=types.SimpleNamespace(get=lambda uid: {"display_name": "Alex Example"}))
    loop = types.SimpleNamespace(
        _services=services_ns, _trace=None,
        _config=types.SimpleNamespace(stream_to_user=True, coding=coding, model=types.SimpleNamespace(name="m")),
        _ctx=types.SimpleNamespace(emit=emit, plan_mode=plan, delegation_depth=depth, conversation_id=conversation,
                                   user_id="owner"))
    return loop, emitted


RECENT = _messages(("user", "come va?", 0), ("assistant", "Bene.", 1), ("user", "di cosa si tratta?", 3))


@pytest.mark.parametrize("options", [{"on": False}, {"plan": True}, {"depth": 1}])
def test_the_hook_changes_nothing_off_or_in_plan_and_delegated_turns(options):
    loop, emitted = _loop(RECENT, **options)
    turn = types.SimpleNamespace(content="Ciao Alex! Ecco.")
    assert asyncio.run(continuity.review(loop, turn, "m1")) == "m1"
    assert turn.content == "Ciao Alex! Ecco." and not emitted


def test_a_greeting_before_a_tool_call_and_in_a_coding_turn_is_trimmed_too():
    """Live 2026-11-22: "Ciao! ..." written before list_directory in the middle of a talk (a turn misread as coding)."""
    loop, emitted = _loop(RECENT, coding=True)
    turn = types.SimpleNamespace(content="Ciao! Capisco, guardiamo insieme.", tool_calls=[{"name": "list_directory"}])
    assert asyncio.run(continuity.review(loop, turn, "m1")) != "m1"
    assert turn.content == "Capisco, guardiamo insieme." and emitted
    loop, emitted = _loop(RECENT)
    failed = types.SimpleNamespace(content="Ciao! Ecco.", call_failed=True)
    assert asyncio.run(continuity.review(loop, failed, "m2")) == "m2" and not emitted


def test_the_hook_trims_with_the_name_of_the_user_record():
    loop, emitted = _loop(RECENT)
    turn = types.SimpleNamespace(content="Ciao Alex! ecco.")
    message_id = asyncio.run(continuity.review(loop, turn, "m1"))
    assert message_id != "m1" and turn.content == "Ecco."
    assert [event.type for event in emitted] == ["message_withdrawn", "message_end", "message_start", "token"]
    old = _messages(("user", "come va?", 0), ("assistant", "Bene.", 1), ("user", "eccomi", 180))
    loop, emitted = _loop(old)
    turn = types.SimpleNamespace(content="Ciao Alex! Ecco.")
    assert asyncio.run(continuity.review(loop, turn, "m2")) == "m2" and not emitted


def test_coding_and_plan_turns_get_no_line():
    services = types.SimpleNamespace(
        settings=types.SimpleNamespace(agent=types.SimpleNamespace(conversation_continuity=True,
                                                                   conversation_continuity_minutes=30)),
        conversations=types.SimpleNamespace(list_messages=lambda cid: RECENT))
    assert continuity.for_turn(services, "c1", True, "") == ("", "")
    assert continuity.for_turn(services, "c1", False, "")[1].startswith(LINE_START)
    services.settings.agent.conversation_continuity = False
    assert continuity.for_turn(services, "c1", False, "note") == ("note", "")
