"""
An answer that is only the person's own message as the prompt shows it, "User: [<date>] <the request>" (qwen3.5:4b
on the first message of a new chat): it was saved as the answer, and `carlegid ask` showed one line that looked like
the question and exited 0. The echo guard
(engine/agents/loop/echo_guard.py) withdraws such a copy and asks once for a real answer. Through the real ChatRunner
with a scripted model.
"""

from __future__ import annotations

import json

from engine.agents.loop import echo_guard
from tests.unit.agents.chat.test_agents_turns import setup
from tests.unit.agents.chat.test_workflow_examples import MODEL
from tests.unit.domains.framework.test_framework_on_demand import _requests, _turn

REQUEST = ("prepara un'animazione 3d con una mela verde che gira dentro un barattolo sopra uno scaffale di una "
           "cucina")
ANSWER = "Ecco la scena: la mela verde gira nel barattolo di vetro sullo scaffale della cucina."


def _answer(text):
    return {"message": {"content": text}, "done": True}


def test_rules():
    assert echo_guard.parrots_request(f"User: [Thu 17/12/2026 09:15] {REQUEST}", REQUEST)
    assert echo_guard.parrots_request(f"[gio 17/12/2026 09:15] {REQUEST}", REQUEST)
    assert echo_guard.parrots_request(f"**Utente:** {REQUEST.upper()}", REQUEST)
    assert not echo_guard.parrots_request(REQUEST, REQUEST)           # no label: a corrected copy may be the answer
    assert not echo_guard.parrots_request(f"User: {ANSWER}", REQUEST)
    assert not echo_guard.parrots_request("User: ripeti", "ripeti")   # asked to repeat
    assert not echo_guard.parrots_request(f"User: {REQUEST}", "")


def test_the_copy_of_the_persons_message_is_withdrawn_and_answered(services, tmp_path, monkeypatch):
    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    services.settings.agent.domain_agents = False
    chat = services.conversations.create_conversation(model=MODEL)
    start = len(seen)
    _turn(runner, fake, chat, REQUEST, scripts=[_answer(f"User: [Thu 17/12/2026 09:15] {REQUEST}"), _answer(ANSWER)])
    requests = _requests(seen, start)
    assert len(requests) == 2
    assert echo_guard.PARROT_NOTE in json.dumps(requests[1]["messages"], ensure_ascii=False)
    answers = [m["content"] for m in services.conversations.list_messages(chat["id"])
               if m["role"] == "assistant" and (m["content"] or "").strip()]
    assert answers == [ANSWER]
