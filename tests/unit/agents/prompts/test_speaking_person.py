"""The person who speaks in a turn is the account's own (live 2026-11-06 15:18: "prova"'s Alfred, masculine, answered
"sono un po' agitata" as MainProfile): her name, body and grammatical gender, and the agreement fix only for a feminine one."""

from __future__ import annotations

import contextvars
import json
from types import SimpleNamespace

from engine.agents.prompts import identity
from engine.assistant.style import assistant_identity, gender_agreement
from engine.core import persons


def _alfred(tmp_path):
    folder = tmp_path / "Synthetic_Person" / "Alfred_Pennyworth_2026-11-06"
    folder.mkdir(parents=True)
    (folder / "person.json").write_text(json.dumps({"id": "alfred", "role": "main", "first_name": "Alfred",
                                                    "last_name": "Pennyworth", "born": "2026-11-06",
                                                    "gender": "masculine", "human_age": 60, "height_cm": 170,
                                                    "owner": "u-prova"}))
    persons.configure(tmp_path, bind=False)        # names only: the roles stay those of the framework


def _services():
    return SimpleNamespace(settings=SimpleNamespace(agent=SimpleNamespace(assistant_gender="feminine",
                                                                          gender_agreement_fix=True)))


def test_an_account_with_its_own_person_speaks_as_him(tmp_path):
    _alfred(tmp_path)

    def turn():
        persons.speak_as(persons.speaker_of(tmp_path, "u-prova"))
        assert identity.assistant_name() == "Alfred" and "a man of 60" in identity.body_line()
        line = assistant_identity.gender_line(_services())
        assert "masculine" in line and "Alfred" in line and "feminine" not in line
        assert not gender_agreement.enabled(_services())                       # never turned feminine
    contextvars.copy_context().run(turn)


def test_the_owner_and_an_account_without_a_person_keep_the_reference_person(tmp_path):
    _alfred(tmp_path)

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
    contextvars.copy_context().run(turn, "alfred")
    assert seen == ["alfred"] and persons.speaker() == persons.MAIN               # never leaks out of its turn
