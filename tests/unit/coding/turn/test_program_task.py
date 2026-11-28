"""
The open program task of a chat (engine/coding/turn/program_task.py): the follow-ups of a program request, what a task
asks for and the craft line of a picture. The live retry of 2026-11-25 15:20: "voglio un immagine di una montagna
innevata falla in python", then "eseguilo e fammi vedere" and "mostrami il file png creato", neither a program request.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from engine.coding.turn.program_task import (PICTURE_HINT, asks_picture, carried, follow_up, picture_hint,
                                             wants_result)

ORIGIN = "voglio un immagine di una montagna innevata falla in python"
RUN = "eseguilo e fammi vedere"
SHOW = "mostrami il file png creato"


def test_the_live_follow_ups_carry_the_task():
    assert carried([ORIGIN], RUN) == ORIGIN
    assert carried([ORIGIN, RUN], SHOW) == ORIGIN
    assert asks_picture(SHOW) and asks_picture(ORIGIN)


@pytest.mark.parametrize("text", ["run it and show me", "rifalla con più neve", "add some trees", "zeig mir das Bild",
                                  "покажи картинку", "运行一下", "実行して", "corrige le script", "muéstrame la imagen"])
def test_follow_ups_in_the_languages(text):
    assert follow_up(text) and carried([ORIGIN], text) == ORIGIN


def test_ordinary_turns_stay_ordinary():
    assert carried(["ciao", "come stai"], SHOW) is None                       # no program request before
    assert carried([ORIGIN, "oggi è stata dura al lavoro, sai, il capo mi ha chiamato tre volte"], RUN) is None
    assert carried([ORIGIN], "grazie, sei stata bravissima") is None          # not a follow-up
    assert carried([ORIGIN], "che tempo fa domani a Roma?") is None
    assert carried([ORIGIN, RUN, RUN, RUN], SHOW) is None                     # further back than three messages
    assert carried([ORIGIN, RUN, RUN], SHOW, turns=3) == ORIGIN
    long = "mostrami " + "una parola " * 30
    assert not follow_up(long)                                                # a long message is a new subject


def test_a_result_is_asked_not_a_question():
    assert wants_result(ORIGIN) and wants_result("draw a snowy mountain using Python")
    assert not wants_result("come si fa un ciclo in python?")


def test_the_craft_line_is_off_by_default_and_only_for_pictures(isolated_settings):
    assert isolated_settings.agent.picture_program_hint is False
    assert picture_hint(isolated_settings, True, ORIGIN) == ""
    on = SimpleNamespace(agent=SimpleNamespace(picture_program_hint=True))
    assert picture_hint(on, True, ORIGIN) == PICTURE_HINT and len(PICTURE_HINT) < 260
    assert picture_hint(on, True, "calcola i numeri primi fino a 100 in python") == ""
    assert picture_hint(on, False, ORIGIN) == ""


def test_the_switches_and_their_defaults(isolated_settings):
    agent = isolated_settings.agent
    assert agent.program_request_follow_ups is True and agent.program_request_run_push is True
    assert agent.program_request_follow_up_turns == 3
