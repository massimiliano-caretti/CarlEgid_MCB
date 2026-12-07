"""Who speaks in a turn: the Entity, CarlEgid, with no body and no studies, in the grammatical gender its owner chose
(storage.legacy_persons off, the default). With the switch on (the rollback) the account's own legacy profile speaks:
her name, body and grammatical gender, and the agreement fix only for a feminine one."""

from __future__ import annotations

import contextvars
import json
from types import SimpleNamespace

import pytest

from engine.agents.prompts import identity
from engine.assistant.style import assistant_identity, gender_agreement
from engine.core import persons


def _card(tmp_path):
    folder = tmp_path / "Synthetic_Person" / "Someone_Else_2026-11-06"
    folder.mkdir(parents=True)
    (folder / "person.json").write_text(json.dumps({"id": "someone", "role": "main", "first_name": "Someone",
                                                    "last_name": "Else", "born": "2026-11-06",
                                                    "gender": "masculine", "human_age": 60, "height_cm": 170,
                                                    "background": ["a degree"], "owner": "u-other"}))


@pytest.fixture()
def legacy(tmp_path):
    _card(tmp_path)
    persons.configure(tmp_path, bind=False, legacy=True)   # names only: the roles stay those of the framework
    yield
    persons.configure(tmp_path, legacy=False)


def _services():
    return SimpleNamespace(settings=SimpleNamespace(agent=SimpleNamespace(assistant_gender="feminine",
                                                                          gender_agreement_fix=True)))


def test_the_entity_speaks_as_carlegid_with_no_body(tmp_path):
    _card(tmp_path)
    persons.configure(tmp_path, legacy=False)

    def turn():
        persons.speak_as(persons.speaker_of(tmp_path, "u-other"))         # an account's card is never read
        assert persons.speaker() == persons.MAIN
        assert identity.assistant_name() == "CarlEgid" and identity.body_line() == ""
        assert identity.background_line(["a degree"]) == ""
        assert identity.identity_line().startswith("You are CarlEgid, a personal assistant")
        assert "a man" not in identity.orchestrator_identity() and "cm tall" not in identity.orchestrator_identity()
        assert "feminine" in assistant_identity.gender_line(_services())   # the owner's choice of grammatical gender
    contextvars.copy_context().run(turn)


def test_with_the_switch_on_an_account_with_its_own_person_speaks_as_him(tmp_path, legacy):
    def turn():
        persons.speak_as(persons.speaker_of(tmp_path, "u-other"))
        assert identity.assistant_name() == "Someone" and "a man of 60" in identity.body_line()
        assert identity.background_line(["a degree"]) == " Yours: a degree."
        line = assistant_identity.gender_line(_services())
        assert "masculine" in line and "Someone" in line and "feminine" not in line
        assert not gender_agreement.enabled(_services())                       # never turned feminine
    contextvars.copy_context().run(turn)


def test_with_the_switch_on_the_owner_keeps_the_reference_person(tmp_path, legacy):
    def turn(user):
        persons.speak_as(persons.speaker_of(tmp_path, user))
        assert persons.speaker() == persons.MAIN
        assert "feminine" in assistant_identity.gender_line(_services()) and gender_agreement.enabled(_services())
    for user in ("u-owner", None):
        contextvars.copy_context().run(turn, user)


def test_each_turn_has_its_own_speaker():
    seen = []

    def turn(person):
        persons.speak_as(person)
        seen.append(persons.speaker())
    contextvars.copy_context().run(turn, "someone")
    assert seen == ["someone"] and persons.speaker() == persons.MAIN               # never leaks out of its turn
