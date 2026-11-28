"""
The personal-chat style rules leave a program's content alone (engine/assistant/style/program_content.py,
agent.program_request_free_content on). The live case of 2026-11-25: a program request in a person's chat was answered
under "about as long as their message".

Rules, then through the real ChatRunner over several turns of a personal chat with agent.plain_conversation on: a
program request gets the turn-note line (the stable prompt and its RULES byte-identical), its answer keeps its closing
question and is never withdrawn as an echo; an ordinary reply still loses its ritual question; the switch off = as
before.
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

from engine.agents.loop import echo_guard
from engine.assistant.style import plain_talk, program_content
from tests.unit.assistant.style.test_plain_talk import fake_loop

LIVE = "voglio un immagine di una montagna innevata  costruiscila scrivendola in python"
CODE = "```python\nfrom PIL import Image\nImage.new('RGB', (800, 600), 'skyblue').save('outputs/m.png')\n```"


def _services(on=True, plain=True):
    return SimpleNamespace(settings=SimpleNamespace(agent=SimpleNamespace(
        program_request_free_content=on, plain_conversation=plain)))


def test_the_length_of_a_program_request_is_ample():
    assert plain_talk.asked(LIVE) == "lean"                                # without services: as before
    assert plain_talk.asked(LIVE, _services()) == "ample"
    assert plain_talk.asked(LIVE, _services(on=False)) == "lean"
    assert plain_talk.asked("sono stanco", _services()) == "lean"           # an ordinary message: as before


def test_the_note_only_for_a_program_request_of_a_personal_turn():
    request = SimpleNamespace(autonomous=False, restricted=False, user_id=None, channel=None)
    assert program_content.note(_services(), request, False, False, None, True) == program_content.NOTE
    assert program_content.note(_services(), request, False, False, None, False) == ""
    assert program_content.note(_services(), request, True, False, None, True) == ""      # coding: its own prompt
    assert program_content.note(_services(on=False), request, False, False, None, True) == ""
    assert program_content.note(_services(plain=False), request, False, False, None, True) == ""


def test_the_plain_talk_hook_and_the_echo_guard_spare_a_program_answer():
    history = [{"role": "user", "content": "ciao"}, {"role": "assistant", "content": "Ciao!"},
               {"role": "user", "content": LIVE}]
    loop = fake_loop(history)
    loop._config.program = True
    loop._services.settings.agent.program_request_free_content = True
    turn = SimpleNamespace(content=f"Ecco lo script:\n{CODE}\nTi piace? E tu?")
    assert asyncio.run(plain_talk.review(loop, turn, "m1")) == "m1" and turn.content.endswith("E tu?")
    assert echo_guard.spared(loop)
    loop._services.settings.agent.program_request_free_content = False
    assert not echo_guard.spared(loop)
    assert asyncio.run(plain_talk.review(loop, turn, "m2")) != "m2"          # off: the trim as before


def test_runner_a_program_request_in_a_personal_chat(services, tmp_path, monkeypatch):
    from engine.agents.chat.runner import ChatTurnRequest
    from tests.unit.agents.chat.test_agents_turns import setup
    from tests.unit.agents.chat.test_workflow_examples import MODEL
    from tests.unit.agents.strategy.test_requirements_attempts import drain

    _, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    services.settings.agent.domain_agents = False
    services.settings.agent.plain_conversation = True
    chat = services.conversations.create_conversation(model=MODEL)

    def answer(text, *replies):
        fake.scripts = [{"message": {"content": reply}, "done": True} for reply in replies]
        start = len(seen)
        asyncio.run(drain(runner.stream_turn(ChatTurnRequest(conversation_id=chat["id"], message=text, model=MODEL,
                                                             language="it", verification="light"))))
        saved = [item["content"] for item in services.conversations.list_messages(chat["id"])
                 if item["role"] == "assistant"]
        return saved[-1], seen[start:]

    reply, requests = answer("sono stanco", "Riposati un po'. E tu come stai?")
    assert reply == "Riposati un po'." and program_content.NOTE not in json.dumps(requests, ensure_ascii=False)
    system = requests[0]["messages"][0]["content"]
    program_answer = f"Ecco lo script che disegna la montagna:\n{CODE}\nE tu come stai?"
    reply, requests = answer(LIVE, program_answer)
    assert reply == program_answer                                            # whole: code and closing question
    assert program_content.NOTE in json.dumps(requests[0]["messages"], ensure_ascii=False)
    assert requests[0]["messages"][0]["content"] == system                    # the stable prompt: byte-identical
    reply, _ = answer("rifalla con più neve, scrivendola in python", program_answer)
    assert reply == program_answer                                            # a near copy of a script: kept
    reply, _ = answer("grazie", "Prego, a te. E tu?")
    assert reply == "Prego, a te."                                            # an ordinary reply: as before
