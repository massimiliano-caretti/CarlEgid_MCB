"""The synthetic persons are never people of the user's life; a person's home never a place (live 2026-11-06)."""

from __future__ import annotations

import pytest

from engine.core import persons
from engine.memory import person_memories as pm
from engine.memory.memory_extractor import EXTRACTION_PROMPT


@pytest.fixture(autouse=True)
def _persons(monkeypatch):
    alfred = persons.Person(id="alfred", role="main", first_name="Alfred", last_name="Pennyworth", gender="masculine")
    monkeypatch.setattr(persons, "_PEOPLE", {**persons._PEOPLE, "alfred": alfred})


def _item(content, description="x", kind="user", name="user-x"):
    return {"type": kind, "name": name, "description": description, "content": content}


@pytest.mark.parametrize("item, said", [
    (_item("L'utente ha un'amica di nome SecondProfile con cui vorrebbe fare una chiamata.",
           "User has a friend named SecondProfile whom they want to call.", name="user-friend-second_profile"),
     "mi farebbe piacere che la chiami adesso e chiacchieri un po' con lei"),
    (_item("Partner name: SecondProfile", "User has a partner named SecondProfile", name="user-partner-second_profile"), "parla con SecondProfile"),
    (_item("Alfred Pennyworth è il fratello dell'utente."), "ciao Alfred"),           # every user's person
    (_item("The user's girlfriend is MainProfile."), "ciao MainProfile come stai"),
])
def test_a_synthetic_person_is_never_saved_as_someone_of_his_life(item, said):
    assert pm.persons_as_relations(item, said)


@pytest.mark.parametrize("item, said", [
    (_item("The user asked MainProfile to talk with her friend SecondProfile and to tell him afterwards.", kind="project"),
     "parla con SecondProfile"),
    (_item("SecondProfile è l'amica di MainProfile."), "chi è SecondProfile?"),
    (_item("La sorella dell'utente si chiama MainProfile."), "mia sorella MainProfile viene domani"),  # his own words: a human of his life
    (_item("La madre di Paola si chiama Someone."), "è venuta anche la madre di Paola che si chiama Someone"),
])
def test_what_may_be_saved(item, said):
    assert pm.persons_as_relations(item, said) == ""


def test_a_persons_home_stays_a_home_never_a_place():
    said = "abbiamo pranzato in un piccolo locale vicino casa di Someone e festeggiato li con dolci"
    english = _item("User had lunch at a small restaurant near Someone on 2026-11-06.", "Lunch near Someone")
    italian = _item("Pranzo in un locale vicino a Someone.")
    assert pm.home_place(english, said) and pm.home_place(italian, said)
    assert english["content"] == "User had lunch at a small restaurant near Someone's home on 2026-11-06."
    assert english["description"] == "Lunch near Someone's home"
    assert italian["content"] == "Pranzo in un locale vicino a casa di Someone."
    untouched = _item("User had lunch near Someone's home.")
    assert pm.home_place(untouched, said) == [] and untouched["content"] == "User had lunch near Someone's home."
    assert pm.home_place(_item("near Someone"), "Someone è venuta a pranzo") == []         # no home spoken of


def test_the_prompt_knows_who_the_synthetic_persons_are():
    rule = pm.persons_rule()
    assert "MainProfile" in rule and "SecondProfile" in rule and "Alfred Pennyworth" in rule and "casa di X" in rule
    assert "{persons_rule}" in EXTRACTION_PROMPT


def test_the_extractor_drops_them_and_keeps_the_rest(services):
    from types import SimpleNamespace

    from tests.unit.memory.test_self_statements import consolidate

    items = [{"name": "user-partner-second_profile", "type": "user", "description": "User has a partner named SecondProfile",
              "content": "Partner name: SecondProfile"},
             {"name": "user-lunch", "type": "project", "description": "Lunch near Someone",
              "content": "User had lunch at a small restaurant near Someone. Why: a birthday. How to apply: ask."}]
    said = "abbiamo pranzato vicino casa di Someone, poi chiedi a SecondProfile come sta"
    saved, prompts = consolidate(services, items, user=said, reply="Che bello!")
    assert [memory["name"] for memory in saved] == ["user-lunch"]
    assert "near Someone's home" in saved[0]["content"] and "SecondProfile" in prompts[0] and "casa di X" in prompts[0]
    off = SimpleNamespace(skip_persons_as_relations=False, persons_rule=False)
    saved, prompts = consolidate(services, items[:1], user=said, reply="Che bello!", settings=off)
    assert [memory["name"] for memory in saved] == ["user-partner-second_profile"] and "casa di X" not in prompts[0]
