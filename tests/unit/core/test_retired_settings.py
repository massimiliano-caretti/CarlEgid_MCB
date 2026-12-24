"""
engine/core/settings/retired.py: a local overlay's sections that nothing reads any more (the legacy person profiles'
cards, friend, personality, the friend's section of before named by her id) are dropped silently before the merge,
so an update never stops the engine nor warns; the retired rollback switch storage.legacy_persons still loads and
changes nothing.
"""

from __future__ import annotations

import logging

import yaml

from engine.core import settings as settings_module
from engine.core.settings import retired

OLD_FRIEND = "oldfriend"
RETIRED_OVERLAY = {
    "legacy_persons": {"main": {"id": "one", "first_name": "One"}, "friend": {"id": "two", "first_name": "Two"}},
    "friend": {"enabled": True},
    "personality": {"dreams": True},
    "two": {"enabled": True},                                       # the section named by the overlay's friend card
    OLD_FRIEND: {"enabled": True, f"{OLD_FRIEND}_calls": [4, 10]},  # recognised by its own keys
    "server": {"lan_access": True},
}


def _files(tmp_path, monkeypatch, overlay: dict, versioned: dict | None = None):
    monkeypatch.delenv("CARLEGID_LOCAL_CONFIG", raising=False)
    config = tmp_path / "settings.yaml"
    config.write_text(yaml.safe_dump(versioned or {"server": {"lan_access": False}, "friend": {"enabled": False}}),
                      encoding="utf-8")
    (tmp_path / "settings.local.yaml").write_text(yaml.safe_dump(overlay), encoding="utf-8")
    return config


def test_an_overlay_s_retired_sections_are_dropped_silently(tmp_path, monkeypatch, caplog):
    raw = settings_module.load_raw_config(_files(tmp_path, monkeypatch, RETIRED_OVERLAY))
    assert raw["server"] == {"lan_access": True}                    # the rest merged as always
    assert not {"legacy_persons", "personality", "two", OLD_FRIEND} & set(raw)
    assert raw["friend"] == {"enabled": False}                      # the versioned file is never filtered
    raw.pop("friend")
    with caplog.at_level(logging.WARNING, logger="engine.core.settings"):
        settings = settings_module._build_settings(raw)
    assert "Unknown sections" not in caplog.text and settings.storage.legacy_persons is False


def test_a_known_section_is_never_taken_for_the_friend_s_one():
    raw = {"agent": {"agent_turns": 3}, "custom": {"custom_calls": 1}}
    assert retired.without_retired(raw, known={"agent"}) == {"agent": {"agent_turns": 3}}
    assert retired.without_retired(None) == {}


def test_the_retired_switch_still_loads_and_changes_nothing(tmp_path, monkeypatch, caplog):
    """An overlay of before that switched the rollback on: read like any other (the retired sections dropped), the
    key loads with no warning, and nothing reads it."""
    overlay = {**RETIRED_OVERLAY, "storage": {"legacy_persons": True}}
    raw = settings_module.load_raw_config(_files(tmp_path, monkeypatch, overlay))
    assert not {"legacy_persons", "personality", "two", OLD_FRIEND} & set(raw)
    assert raw["friend"] == {"enabled": False} and raw["storage"] == {"legacy_persons": True}
    raw.pop("friend")
    with caplog.at_level(logging.WARNING, logger="engine.core.settings"):
        settings = settings_module._build_settings(raw)
    assert settings.storage.legacy_persons is True and not caplog.text


def test_a_retired_key_of_a_section_that_stays_is_dropped_silently(tmp_path, monkeypatch, caplog):
    """interface.canvas_documents (the old canvas document editor, removed 2026-12-14) in an overlay of before: the
    engine starts, the rest of the section is read; a permission of the removed canvas_document tool is a free key."""
    overlay = {"interface": {"canvas_documents": True, "memory_clock": False},
               "agent": {"permissions": {"canvas_document": "ask"}}}
    raw = settings_module.load_raw_config(_files(tmp_path, monkeypatch, overlay, {"interface": {"memory_clock": True}}))
    assert raw["interface"] == {"memory_clock": False}
    with caplog.at_level(logging.WARNING, logger="engine.core.settings"):
        settings = settings_module._build_settings(raw)
    assert settings.interface.memory_clock is False and not hasattr(settings.interface, "canvas_documents")
    assert "Unknown settings" not in caplog.text
