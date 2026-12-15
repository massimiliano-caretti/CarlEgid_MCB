"""
The gender CarlEgid uses about itself, as once chosen in the interface (the question and its routes were deleted with
UI-26, 2026-12-15): a choice already saved in <data_dir>/assistant_identity.json is still laid over the configuration at
start; feminine switches the Italian agreement fix on; no file = the configuration.
"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from engine.assistant.style import gender_choice
from engine.assistant.style.assistant_identity import GENDER_LINES, gender_line


def _settings(tmp_path, gender="neutral"):
    return SimpleNamespace(paths=SimpleNamespace(data_dir=tmp_path),
                           agent=SimpleNamespace(assistant_gender=gender, gender_agreement_fix=False))


def test_no_file_leaves_the_configuration(tmp_path):
    settings = _settings(tmp_path, "feminine")
    assert gender_choice.load_saved(settings) is False and settings.agent.assistant_gender == "feminine"


@pytest.mark.parametrize("gender", ["feminine", "masculine", "machine"])
def test_a_saved_choice_is_loaded_at_start(tmp_path, gender):
    (tmp_path / gender_choice.FILE_NAME).write_text(json.dumps({"gender": gender}), encoding="utf-8")
    fresh = _settings(tmp_path)
    assert gender_choice.load_saved(fresh) and fresh.agent.assistant_gender == gender
    assert fresh.agent.gender_agreement_fix is (gender == "feminine")
    assert gender_line(SimpleNamespace(settings=fresh)) == GENDER_LINES[gender]


@pytest.mark.parametrize("content", ['{"gender": "robot"}', "{not json"])
def test_an_unknown_value_or_a_broken_file_is_ignored(tmp_path, content):
    (tmp_path / gender_choice.FILE_NAME).write_text(content, encoding="utf-8")
    settings = _settings(tmp_path, "masculine")
    assert gender_choice.load_saved(settings) is False and settings.agent.assistant_gender == "masculine"


def test_the_machine_line_asks_for_no_gendered_self_words():
    assert "without a grammatical gender" in GENDER_LINES["machine"] and "ho finito" in GENDER_LINES["machine"]
    assert gender_line(SimpleNamespace(settings=_settings(None, "neutral"))) == ""          # neutral: as before


def test_the_routes_are_gone():
    import importlib.util

    from engine.app.features import ROUTERS

    assert importlib.util.find_spec("engine.api.routes.system.identity") is None
    assert not [path for _, path in ROUTERS if path.endswith(".identity:router")]
