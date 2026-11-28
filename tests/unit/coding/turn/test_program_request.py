"""
A request made by writing a program (engine/coding/turn/program_request.py) and the thinking policy it gets
(engine/agents/loop/adaptive_thinking.py). The live case of 2026-11-25, a person's chat: "voglio un immagine di una
montagna innevata costruiscila scrivendola in python" was neither coding nor thought about.
"""

from __future__ import annotations

import pytest

from engine.agents.loop import adaptive_thinking as at
from engine.coding.turn.program_request import has_means, is_program_request
from engine.coding.turn.task_detection import is_coding_request

LIVE = "voglio un immagine di una montagna innevata  costruiscila scrivendola in python"

PROGRAM = [
    LIVE, "draw a snowy mountain using Python", "make me a picture of a cat with a script",
    "generate the chart in matplotlib", "dessine une montagne enneigée en Python", "fais une image avec un script",
    "dibuja una montaña nevada con Python", "escribe un programa que dibuje una montaña",
    "zeichne einen verschneiten Berg mit Python", "schreib ein Programm, das einen Berg zeichnet",
    "desenhe uma montanha nevada em Python", "crie uma imagem escrevendo código",
    "нарисуй заснеженную гору на Python", "напиши программу которая рисует гору",
    "用Python画一座雪山", "写一个程序画雪山", "Pythonで雪山の絵を描いて", "コードを書いて雪山を描いて",
]
NOT_PROGRAM = [
    "ciao come stai?", "voglio un'immagine di una montagna innevata", "ho visto un pitone allo zoo",
    "andiamo in vacanza a Java", "mi dai il codice fiscale?", "scrivimi una poesia sulla neve",
    "dormi con un cuscino", "with a pillow and a turtle", "dessine-moi un mouton",
]


def test_the_live_message_was_no_coding_request_and_is_a_program_request():
    assert not is_coding_request(LIVE)
    assert is_program_request(LIVE) and is_program_request(LIVE, person=True)


@pytest.mark.parametrize("text", PROGRAM)
def test_program_requests_in_the_nine_languages(text):
    assert is_program_request(text, person=True), text


@pytest.mark.parametrize("text", NOT_PROGRAM)
def test_everyday_messages_are_not(text):
    assert not is_program_request(text, person=True), text


def test_work_talk_in_a_persons_chat_is_never_one():
    told = "oggi ho programmato in python tutto il giorno"
    assert not is_program_request(told, person=True)
    assert has_means("I'm working with python") and not is_program_request("I'm working with python all day", True)


def test_a_coding_request_is_one_too():
    assert is_program_request("scrivi uno script che disegni una montagna")
    assert is_program_request("") is False


@pytest.mark.parametrize("effort", ["normal", None])
def test_program_requests_get_the_adaptive_policy(effort):
    common = dict(has_thinking=True, coding=False, effort=effort, explicit_think=False)
    assert at.think_mode(**common) == at.NEVER                       # an ordinary chat turn: as before
    assert at.think_mode(**common, program=True) == at.ADAPTIVE
    assert at.think_mode(**{**common, "has_thinking": False}, program=True) is None   # no capability: no field
    assert at.think_mode(**common, program=True, fast_mode=True) == at.NEVER          # the user's choices win
    assert at.think_mode(**{**common, "effort": "fast"}, program=True) == at.NEVER
    assert at.think_mode(**common, program=True, adaptive_enabled=False) == at.NEVER


def test_a_repair_asked_by_a_result_check_thinks():
    decision = at.decide(at.ADAPTIVE, at.StepOutcome(tools=[("run_python", True)], repair_asked=True))
    assert decision.think is True and decision.reason == "a result check asked a repair"
    plain = at.decide(at.ADAPTIVE, at.StepOutcome(tools=[("run_python", True)]))
    assert plain.think is False


def test_the_switches_and_their_defaults(isolated_settings):
    agent = isolated_settings.agent                                  # config/settings.yaml
    assert agent.program_request_thinking is True and agent.program_request_free_content is True
    assert agent.visual_check is True                                # owner 2026-11-25: on
    assert agent.program_request_compact_context is False            # until the owner's A/B
    assert (agent.visual_check_min_score, agent.program_request_compact_turns) == (4, 3)
