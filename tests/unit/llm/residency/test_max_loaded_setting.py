"""
ollama.max_loaded_models (owner decision 2026-10-29): empty / null = the detected limit of models Ollama keeps loaded
(engine/llm/residency/ollama_limits.py: the systemd override, the server's environment, CarlEgid's own, default 3); a
positive integer overrides it (a remote or containerised Ollama). The residency policy uses it, and the doctor row
shows the limit with its source (setting / detected / default); an invalid value is ignored and reported.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from engine.core.settings.models import OllamaSettings
from engine.llm.residency import ollama_limits, ollama_tuning


@pytest.fixture()
def nothing_detected(tmp_path, monkeypatch):
    from engine.llm.residency.memory_planner import policy

    monkeypatch.setattr(policy, "OLLAMA_OVERRIDE_FILE", tmp_path / "carlegid.conf")
    monkeypatch.setattr(ollama_tuning, "_cache", None)
    monkeypatch.delenv("OLLAMA_MAX_LOADED_MODELS", raising=False)
    return monkeypatch


def test_the_setting_is_typed_and_empty_by_default():
    assert OllamaSettings().max_loaded_models is None
    from engine.core.settings.loading import get_settings
    assert get_settings().ollama.max_loaded_models is None                 # config/settings.yaml: empty


@pytest.mark.parametrize("value, expected", [
    (None, None), ("", None), (0, None), (-2, None), ("abc", None), (True, None), (2.5, None),
    (4, 4), ("6", 6), (" 2 ", 2),
])
def test_configured_limit(value, expected):
    assert ollama_limits.configured_limit(value) == expected


def test_sources(nothing_detected):
    assert ollama_limits.max_loaded_limit(None) == (3, "default")
    nothing_detected.setenv("OLLAMA_MAX_LOADED_MODELS", "5")
    assert ollama_limits.max_loaded_limit(None) == (5, "detected")
    assert ollama_limits.max_loaded_limit("") == (5, "detected")
    assert ollama_limits.max_loaded_limit(2) == (2, "setting")            # the setting wins over the detection
    assert ollama_limits.max_loaded_models(8) == 8 and ollama_limits.max_loaded_models() == 5
    assert ollama_limits.max_loaded_limit(0) == (5, "detected")           # not positive: ignored


def test_residency_uses_the_setting(nothing_detected):
    from engine.llm.residency.residency import ResidencyPolicy

    nothing_detected.setenv("OLLAMA_MAX_LOADED_MODELS", "5")
    policy = ResidencyPolicy(None)
    assert policy.max_loaded_setting is None
    policy.max_loaded_setting = 1
    assert asyncio.run(policy.can_coexist(["a:1b", "b:1b"])) is False     # 2 models > the configured 1


def test_container_passes_the_setting(services):
    assert services.residency.max_loaded_setting is None


def _services(value):
    return SimpleNamespace(settings=SimpleNamespace(ollama=SimpleNamespace(max_loaded_models=value)))


def test_doctor_row(nothing_detected):
    from engine.maintenance.doctor_capabilities import loaded_models_check

    row = loaded_models_check(_services(None))
    assert row["id"] == "ollama_loaded_models" and row["status"] == "info" and "source: default" in row["detail"]
    assert "3 models" in row["detail"]
    row = loaded_models_check(_services(2))
    assert row["status"] == "ok" and "2 models" in row["detail"] and "source: setting" in row["detail"]
    nothing_detected.setenv("OLLAMA_MAX_LOADED_MODELS", "4")
    assert "source: detected" in loaded_models_check(_services(""))["detail"]
    row = loaded_models_check(_services("many"))
    assert row["status"] == "warn" and "not a positive integer" in row["detail"] and "source: detected" in row["detail"]
