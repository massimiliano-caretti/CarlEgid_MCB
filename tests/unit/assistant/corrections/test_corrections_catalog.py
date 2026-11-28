"""
Every correction in one list (engine/assistant/corrections/catalog.py, TODO_LIST R28.2): each
kind the registry may count has its entry and rule; the chat gates are read from their own list; every in-place fix
names a function that exists.
"""

from __future__ import annotations

import importlib

from engine.assistant.corrections import catalog


def test_every_kind_a_check_may_record_has_its_entry_and_rule():
    names = {entry.name for entry in catalog.entries()}
    assert {"formal_you", "deflection", "her_gender", "mid_capitals"} <= names
    assert all(entry.rule.strip() and entry.where in ("talk", "chat", "any", "dream", "line")
               and entry.how in ("rewrite", "fix") for entry in catalog.entries())
    assert len(names) == len(catalog.entries())                          # one entry per kind


def test_the_chat_gates_are_read_from_their_own_list():
    gates = [entry for entry in catalog.entries() if entry.module.startswith("engine.agents.loop.")]
    assert {"own_name", "multi_part", "non_words", "owner_echo"} <= {entry.name for entry in gates}
    for entry in gates:
        assert hasattr(importlib.import_module(entry.module), "note")


def test_every_fix_names_a_function_that_exists():
    for _, _, _, function in catalog.FIXES:
        module, _, name = function.rpartition(".")
        assert callable(getattr(importlib.import_module(module), name)), function
    assert catalog.by_name("wish_of_the_hour").how == "fix" and catalog.by_name("nothing such") is None


def test_every_correction_says_the_languages_it_reads():
    assert catalog.by_name("formal_you").languages == ("it",) and catalog.by_name("deflection").languages == ("it", "en")
    assert all(set(entry.languages) <= {"it", "en"} and entry.languages for entry in catalog.entries())
