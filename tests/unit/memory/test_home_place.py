"""Someone's home never becomes a place in a memory (memory.home_place), in the prompt and before saving."""

from __future__ import annotations

from types import SimpleNamespace

from engine.memory.home_place import RULE, home_place
from engine.memory.memory_extractor import EXTRACTION_PROMPT
from tests.unit.memory.test_self_statements import consolidate

SAID = "ieri ho montato una mensola nel garage vicino casa di Irma e poi ho verniciato il cancello"


def _item(content, description="x", kind="user", name="user-x"):
    return {"type": kind, "name": name, "description": description, "content": content}


def test_a_home_stays_a_home_never_a_place():
    english = _item("User fixed a shelf in a garage near Irma on 2026-11-13.", "Shelf near Irma")
    italian = _item("Mensola in un garage vicino a Irma.")
    assert home_place(english, SAID) and home_place(italian, SAID)
    assert english["content"] == "User fixed a shelf in a garage near Irma's home on 2026-11-13."
    assert english["description"] == "Shelf near Irma's home"
    assert italian["content"] == "Mensola in un garage vicino a casa di Irma."
    untouched = _item("User fixed a shelf near Irma's home.")
    assert home_place(untouched, SAID) == [] and untouched["content"] == "User fixed a shelf near Irma's home."
    assert home_place(_item("near Irma"), "Irma ha comprato la vernice") == []           # no home spoken of


def test_the_home_rule_is_on_and_in_the_prompt(services, isolated_settings):
    assert isolated_settings.memory.home_place is True                        # config/settings.yaml
    assert "{home_rule}" in EXTRACTION_PROMPT
    items = [{"name": "user-shelf", "type": "project", "description": "Shelf near Irma",
              "content": "User fixed a shelf in a garage near Irma. Why: a spare day. How to apply: ask."}]
    saved, prompts = consolidate(services, items, user=SAID, reply="Bel lavoro!", settings=isolated_settings.memory)
    assert RULE in prompts[0] and prompts[0].count("casa di X") == 1
    assert "(the language the user writes in).\n\"casa di X\"" in prompts[0]
    assert [memory["name"] for memory in saved] == ["user-shelf"]
    assert "near Irma's home" in saved[0]["content"]                            # home_place


def test_the_home_switch_off(services):
    item = {"name": "user-dinner", "type": "project", "description": "Dinner near Irma",
            "content": "User had dinner near Irma. Why: a new job. How to apply: ask."}
    off = SimpleNamespace(home_place=False)
    saved, prompts = consolidate(services, [dict(item)], user=SAID, reply="Bel lavoro!", settings=off)
    assert "casa di X" not in prompts[0] and "near Irma's home" not in saved[0]["content"]
