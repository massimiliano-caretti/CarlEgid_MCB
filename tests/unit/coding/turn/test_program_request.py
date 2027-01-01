"""
A request made by writing a program (engine/coding/turn/program_request.py) and the thinking policy it gets
(engine/agents/loop/adaptive_thinking.py). The case: a picture asked, to be drawn in Python, was neither
coding nor thought about.
"""

from __future__ import annotations

import pytest

from engine.agents.loop import adaptive_thinking as at
from engine.coding.turn.program_request import is_program_request
from engine.coding.turn.task_detection import is_coding_request

ASKED = "mi serve il disegno di una bicicletta in un cortile fallo in python"

PROGRAM = [
    ASKED, "draw a red bicycle using Python", "make me a picture of a cat with a script",
    "generate the chart in matplotlib", "dessine un vélo rouge en Python", "fais une image avec un script",
    "dibuja una bicicleta roja con Python", "escribe un programa que dibuje una bicicleta",
    "zeichne ein rotes Fahrrad mit Python", "schreib ein Programm, das ein Fahrrad zeichnet",
    "desenhe uma bicicleta vermelha em Python", "crie uma imagem escrevendo código",
    "нарисуй красный велосипед на Python", "напиши программу которая рисует велосипед",
    "用Python画一辆红色自行车", "写一个程序画自行车", "Pythonで赤い自転車の絵を描いて", "コードを書いて自転車を描いて",
]
NOT_PROGRAM = [
    "ciao come stai?", "mi serve il disegno di una bicicletta in un cortile", "ho visto un pitone allo zoo",
    "andiamo in vacanza a Java", "mi dai il codice fiscale?", "scrivimi una filastrocca sul tram",
    "dormi con un cuscino", "with a pillow and a turtle", "dessine-moi un mouton",
]


def test_the_message_is_no_coding_request_and_is_a_program_request():
    assert not is_coding_request(ASKED)
    assert is_program_request(ASKED)


@pytest.mark.parametrize("text", PROGRAM)
def test_program_requests_in_the_nine_languages(text):
    assert is_program_request(text), text


@pytest.mark.parametrize("text", NOT_PROGRAM)
def test_everyday_messages_are_not(text):
    assert not is_program_request(text), text


def test_a_coding_request_is_one_too():
    assert is_program_request("scrivi uno script che disegni una bicicletta")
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
