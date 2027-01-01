"""
engine/core/settings/retired.py: a local overlay's sections and keys that nothing reads any more are dropped silently
before the merge, so an update never stops the engine nor warns.
"""

from __future__ import annotations

import logging

import pytest
import yaml

from engine.core import settings as settings_module
from engine.core.settings import retired

OLD_FRIEND = "oldfriend"
RETIRED_OVERLAY = {
    "legacy_persons": {"main": {"id": "one", "first_name": "One"}, "friend": {"id": "two", "first_name": "Two"}},
    "friend": {"enabled": True},
    "personality": {"dreams": True},
    "extensions": {"link": {"url": "http://127.0.0.1:8801", "token": "a-token"}},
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
    assert not {"legacy_persons", "personality", "extensions", "two", OLD_FRIEND} & set(raw)
    assert raw["friend"] == {"enabled": False}                      # the versioned file is never filtered
    raw.pop("friend")
    with caplog.at_level(logging.WARNING, logger="engine.core.settings"):
        settings = settings_module._build_settings(raw)
    assert "Unknown sections" not in caplog.text and settings.server.lan_access is True


def test_a_known_section_is_never_taken_for_the_friend_s_one():
    raw = {"agent": {"agent_turns": 3}, "custom": {"custom_calls": 1}}
    assert retired.without_retired(raw, known={"agent"}) == {"agent": {"agent_turns": 3}}
    assert retired.without_retired(None) == {}


OLD_SWITCHES = {
    "storage": {"legacy_persons": True, "chat_spaces": True},
    "agent": {"personal_identity": "warm", "answer_person_swap_check": True, "answer_errand_check": False,
              "answer_friend_talk_check": False, "answer_sense_check": False, "gender_agreement_fix": True, "addressee_fix": True,
              "answer_deeds_check": True, "answer_kin_check": True, "assistant_gender": "feminine"},
    "presence": {"tone_from_text": True, "irony_context": True, "here_and_now": "voice"},
    "memory": {"skip_persons_as_relations": True, "persons_rule": True, "home_place": False},
}


def test_an_overlay_with_every_deleted_switch_still_loads_in_silence(tmp_path, monkeypatch, caplog):
    """The switches whose code was deleted, all set in an overlay of before: the engine starts with no warning, the
    other keys of the same sections are read, and no deleted key is left anywhere."""
    from engine.core.settings import config_files

    with caplog.at_level(logging.WARNING, logger="engine.core.settings"):
        raw = settings_module.load_raw_config(_files(tmp_path, monkeypatch, {**RETIRED_OVERLAY, **OLD_SWITCHES}))
        raw.pop("friend")
        settings = settings_module._build_settings(raw)
    assert not caplog.text and config_files.IGNORED_LOCAL_KEYS == []
    assert raw["agent"] == {"assistant_gender": "feminine"} and raw["memory"] == {"home_place": False}
    assert raw["presence"] == {"here_and_now": "voice"} and settings.presence.here_and_now == "voice"
    assert settings.agent.assistant_gender == "feminine" and settings.memory.home_place is False
    assert "storage" not in raw and not hasattr(settings, "storage")
    for section in ("agent", "memory", "presence"):
        assert not [key for key in retired.RETIRED_KEYS[section] if hasattr(getattr(settings, section), key)]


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
