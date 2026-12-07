"""The legacy profile names never saved as people of the user's life (live 2026-11-06). Retired 2026-12-07: the
switches are off (CarlEgid has no persons); these tests keep the rollback (true = as before) working until the module
goes. Someone's home: tests/unit/memory/test_home_place.py."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from engine.memory import person_memories as pm
from engine.memory.memory_extractor import EXTRACTION_PROMPT

NAME = "CarlEgid"


@pytest.fixture(autouse=True)
def _profiles(monkeypatch):
    monkeypatch.setattr(pm, "synthetic_names", lambda: [NAME])


def _item(content, description="x", kind="user", name="user-x"):
    return {"type": kind, "name": name, "description": description, "content": content}


@pytest.mark.parametrize("item, said", [
    (_item(f"L'utente ha un'amica di nome {NAME} con cui vorrebbe fare una chiamata.",
           f"User has a friend named {NAME} whom they want to call.", name="user-friend"),
     "mi farebbe piacere che la chiami adesso e chiacchieri un po' con lei"),
    (_item(f"Partner name: {NAME}", f"User has a partner named {NAME}", name="user-partner"), f"parla con {NAME}"),
    (_item(f"The user's girlfriend is {NAME}."), f"ciao {NAME} come stai"),
])
def test_a_profile_name_is_never_saved_as_someone_of_his_life(item, said):
    assert pm.persons_as_relations(item, said)


@pytest.mark.parametrize("item, said", [
    (_item(f"The user asked the assistant to talk with {NAME}'s friend.", kind="project"), f"parla con {NAME}"),
    (_item(f"La sorella dell'utente si chiama {NAME}."), f"mia sorella {NAME} viene domani"),  # his own words
    (_item("La madre di una collega si chiama come sua zia."), "è venuta anche la madre di una collega"),
])
def test_what_may_be_saved(item, said):
    assert pm.persons_as_relations(item, said) == ""


def test_the_rule_names_the_profiles():
    rule = pm.persons_rule()
    assert NAME in rule and "casa di X" in rule
    assert "{persons_rule}" in EXTRACTION_PROMPT


def test_retired_by_default_and_the_rollback_drops_them(services, isolated_settings):
    from tests.unit.memory.test_self_statements import consolidate

    assert isolated_settings.memory.skip_persons_as_relations is False                 # config/settings.yaml
    assert isolated_settings.memory.persons_rule is False
    items = [{"name": "user-partner", "type": "user", "description": f"User has a partner named {NAME}",
              "content": f"Partner name: {NAME}"},
             {"name": "user-lunch", "type": "project", "description": "Lunch with a colleague",
              "content": "User had lunch with a colleague. Why: a birthday. How to apply: ask."}]
    said = f"abbiamo pranzato con una collega, poi chiedi a {NAME} come sta"
    rollback = SimpleNamespace(skip_persons_as_relations=True, persons_rule=True)
    saved, prompts = consolidate(services, items, user=said, reply="Che bello!", settings=rollback)
    assert [memory["name"] for memory in saved] == ["user-lunch"] and "profiles in this program" in prompts[0]
    saved, prompts = consolidate(services, items[:1], user=said, reply="Che bello!",
                                 settings=isolated_settings.memory)
    assert [memory["name"] for memory in saved] == ["user-partner"] and "profiles in this program" not in prompts[0]
