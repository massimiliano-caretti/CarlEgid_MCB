"""
17 December (`carlegid ask`, qwen3.5:4b, the first message of a new chat): the whole answer was the person's own
message as the prompt shows it, "User: [Thu 17/12/2026 10:57] creami un animazione 3d...", and it was saved as the
answer; the terminal showed one line that looked like the question and exited 0. The echo guard
(engine/agents/loop/echo_guard.py) withdraws such a copy and asks once for a real answer. Through the real ChatRunner
with a scripted model.
"""

from __future__ import annotations

import json

from engine.agents.loop import echo_guard
from tests.unit.agents.chat.test_agents_turns import setup
from tests.unit.agents.chat.test_workflow_examples import MODEL
from tests.unit.domains.framework.test_framework_on_demand import _requests, _turn

REQUEST = ("creami un animazione 3d di un pesce rosso che sta dentro un acquario a forma sferica su un tavolo in "
           "una sala")
ANSWER = "Ecco la scena: un pesce rosso nuota nella boccia sferica sul tavolo del salotto."


def _answer(text):
    return {"message": {"content": text}, "done": True}


def test_rules():
    assert echo_guard.parrots_request(f"User: [Thu 17/12/2026 10:57] {REQUEST}", REQUEST)
    assert echo_guard.parrots_request(f"[gio 17/12/2026 10:57] {REQUEST}", REQUEST)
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
    _turn(runner, fake, chat, REQUEST, scripts=[_answer(f"User: [Thu 17/12/2026 10:57] {REQUEST}"), _answer(ANSWER)])
    requests = _requests(seen, start)
    assert len(requests) == 2
    assert echo_guard.PARROT_NOTE in json.dumps(requests[1]["messages"], ensure_ascii=False)
    answers = [m["content"] for m in services.conversations.list_messages(chat["id"])
               if m["role"] == "assistant" and (m["content"] or "").strip()]
    assert answers == [ANSWER]
