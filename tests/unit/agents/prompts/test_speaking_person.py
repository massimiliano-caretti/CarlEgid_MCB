"""Who speaks in a turn: the Entity, CarlEgid, with no body and no studies, in the grammatical gender its owner chose,
whatever card an earlier layout left in the data folder."""

from __future__ import annotations

import contextvars
import json
from types import SimpleNamespace

from engine.agents.prompts import identity
from engine.assistant.style import assistant_identity
from engine.core import persons


def _card(tmp_path):
    folder = tmp_path / "accounts" / "Someone_Else_2026-11-06"
    folder.mkdir(parents=True)
    (folder / "person.json").write_text(json.dumps({"id": "someone", "role": "main", "first_name": "Someone",
                                                    "last_name": "Else", "born": "2026-11-06",
                                                    "gender": "masculine", "human_age": 60, "height_cm": 170,
                                                    "background": ["a degree"], "owner": "u-other"}))


def _services():
    return SimpleNamespace(settings=SimpleNamespace(agent=SimpleNamespace(assistant_gender="feminine",
                                                                          gender_agreement_fix=True)))


def test_the_entity_speaks_as_carlegid_with_no_body(tmp_path):
    _card(tmp_path)

    def turn():
        persons.speak_as(persons.MAIN)                                   # what every chat turn sets
        assert identity.assistant_name() == "CarlEgid" and persons.name() == "CarlEgid"
        assert identity.identity_line().startswith("You are CarlEgid, a personal assistant")
        assert "a man" not in identity.orchestrator_identity() and "cm tall" not in identity.orchestrator_identity()
        assert "Someone" not in identity.orchestrator_identity() + identity.coding_identity()
        assert "feminine" in assistant_identity.gender_line(_services())   # the owner's choice of grammatical gender
    contextvars.copy_context().run(turn)


def test_each_turn_has_its_own_mark():
    seen = []

    def turn(person):
        persons.speak_as(person)
        seen.append(persons.speaking())
    contextvars.copy_context().run(turn, persons.MAIN)
    assert seen == [persons.MAIN] and persons.speaking() is None                  # never leaks out of its turn
