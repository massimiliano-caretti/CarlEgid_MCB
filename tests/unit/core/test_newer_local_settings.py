"""
engine/core/settings/config_files.py without_unknown: a local overlay written for a newer version (a key this version's
sections do not have) is dropped with a warning instead of stopping the engine (docs/UPDATES.md: readable by the
previous version); the versioned file's own unknown keys still stop it, named; the doctor's settings row lists what
was ignored.
"""

from __future__ import annotations

import logging

import pytest
import yaml

from engine.core import settings as settings_module
from engine.core.settings import config_files


def _files(tmp_path, monkeypatch, overlay: dict, versioned: dict | None = None):
    monkeypatch.delenv("CARLEGID_LOCAL_CONFIG", raising=False)
    config = tmp_path / "settings.yaml"
    config.write_text(yaml.safe_dump(versioned or {"server": {"lan_access": False}, "engines": {}}), encoding="utf-8")
    (tmp_path / "settings.local.yaml").write_text(yaml.safe_dump(overlay), encoding="utf-8")
    return config


def test_a_newer_version_s_local_key_is_ignored_with_a_warning(tmp_path, monkeypatch, caplog):
    overlay = {"server": {"lan_access": True}, "engines": {"a_newer_option": ["x"]}}
    with caplog.at_level(logging.WARNING, logger="engine.core.settings"):
        raw = settings_module.load_raw_config(_files(tmp_path, monkeypatch, overlay))
        built = settings_module._build_settings(raw)
    assert "a_newer_option" not in raw["engines"] and raw["server"] == {"lan_access": True}
    assert built.server.lan_access is True                          # the rest of the overlay still applies
    assert config_files.IGNORED_LOCAL_KEYS == ["engines.a_newer_option"]
    assert "engines.a_newer_option" in caplog.text and "ignored" in caplog.text


def test_the_versioned_file_s_unknown_key_still_stops_the_engine(tmp_path, monkeypatch):
    versioned = {"server": {"lan_access": False}, "engines": {"a_typo": 1}}
    raw = settings_module.load_raw_config(_files(tmp_path, monkeypatch, {"engines": {"a_typo": 2}}, versioned))
    assert raw["engines"] == {"a_typo": 2}                          # held by settings.yaml too: kept, so named below
    with pytest.raises(ValueError, match=r"engines\.a_typo"):
        settings_module._build_settings(raw)
    assert config_files.IGNORED_LOCAL_KEYS == []


def test_a_clean_overlay_ignores_nothing(tmp_path, monkeypatch, caplog):
    with caplog.at_level(logging.WARNING, logger="engine.core.settings"):
        settings_module.load_raw_config(_files(tmp_path, monkeypatch, {"server": {"lan_access": True}}))
    assert config_files.IGNORED_LOCAL_KEYS == [] and "ignored" not in caplog.text


def test_the_doctor_lists_the_ignored_keys(monkeypatch):
    from types import SimpleNamespace

    from engine.maintenance import doctor_capabilities

    monkeypatch.setattr(config_files, "IGNORED_LOCAL_KEYS", ["engines.a_newer_option"])
    monkeypatch.setattr("engine.core.settings.integration_sections.config_problems", lambda settings: [])
    monkeypatch.setattr("engine.core.features.problems", lambda settings: [])
    row = doctor_capabilities.settings_check(SimpleNamespace(settings=SimpleNamespace()))
    assert row["status"] == "warn" and "engines.a_newer_option" in row["detail"]
