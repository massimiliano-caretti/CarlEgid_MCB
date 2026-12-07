"""Someone's home never becomes a place in a memory (memory.home_place; live 2026-11-06), and since 2026-12-07 the
extraction prompt carries no rule about the legacy profiles (memory.persons_rule off: CarlEgid has no persons)."""

from __future__ import annotations

from types import SimpleNamespace

from engine.memory.home_place import RULE, home_place
from engine.memory.memory_extractor import EXTRACTION_PROMPT
from tests.unit.memory.test_self_statements import consolidate

SAID = "abbiamo pranzato in un piccolo locale vicino casa di Nonna e festeggiato li con dolci"
PROFILES = "profiles in this program"


def _item(content, description="x", kind="user", name="user-x"):
    return {"type": kind, "name": name, "description": description, "content": content}


def test_a_home_stays_a_home_never_a_place():
    english = _item("User had lunch at a small restaurant near Nonna on 2026-11-06.", "Lunch near Nonna")
    italian = _item("Pranzo in un locale vicino a Nonna.")
    assert home_place(english, SAID) and home_place(italian, SAID)
    assert english["content"] == "User had lunch at a small restaurant near Nonna's home on 2026-11-06."
    assert english["description"] == "Lunch near Nonna's home"
    assert italian["content"] == "Pranzo in un locale vicino a casa di Nonna."
    untouched = _item("User had lunch near Nonna's home.")
    assert home_place(untouched, SAID) == [] and untouched["content"] == "User had lunch near Nonna's home."
    assert home_place(_item("near Nonna"), "Nonna è venuta a pranzo") == []           # no home spoken of


def test_the_settings_retire_the_persons_rules_and_keep_the_home(isolated_settings):
    memory = isolated_settings.memory                                         # config/settings.yaml
    assert memory.persons_rule is False and memory.skip_persons_as_relations is False
    assert memory.home_place is True
    assert "{home_rule}" in EXTRACTION_PROMPT and "{persons_rule}" in EXTRACTION_PROMPT


def test_the_extraction_prompt_has_no_person_rule_and_the_home_is_kept(services, isolated_settings, monkeypatch):
    from engine.memory import memory_extractor

    checked = []
    monkeypatch.setattr(memory_extractor, "persons_as_relations", lambda item, said: checked.append(item) or "")
    items = [{"name": "user-lunch", "type": "project", "description": "Lunch near Nonna",
              "content": "User had lunch at a small restaurant near Nonna. Why: a birthday. How to apply: ask."}]
    saved, prompts = consolidate(services, items, user=SAID, reply="Che bello!", settings=isolated_settings.memory)
    assert PROFILES not in prompts[0]                                            # the person rule is gone
    assert RULE in prompts[0] and prompts[0].count("casa di X") == 1             # the home rule stays, on its own
    assert "(the language the user writes in).\n\"casa di X\"" in prompts[0]
    assert [memory["name"] for memory in saved] == ["user-lunch"]
    assert "near Nonna's home" in saved[0]["content"]                            # home_place, under its new key
    assert checked == []                                                         # the persons check never runs


def test_the_home_switch_off_and_the_rollback(services):
    item = {"name": "user-lunch", "type": "project", "description": "Lunch near Nonna",
            "content": "User had lunch near Nonna. Why: a birthday. How to apply: ask."}
    off = SimpleNamespace(home_place=False)
    saved, prompts = consolidate(services, [dict(item)], user=SAID, reply="Che bello!", settings=off)
    assert "casa di X" not in prompts[0] and "near Nonna's home" not in saved[0]["content"]
    rollback = SimpleNamespace(persons_rule=True, skip_persons_as_relations=True, home_place=True)
    saved, prompts = consolidate(services, [dict(item)], user=SAID, reply="Che bello!", settings=rollback)
    assert PROFILES in prompts[0] and prompts[0].count("casa di X") == 1          # the persons rule holds it once
    assert "near Nonna's home" in saved[0]["content"]
