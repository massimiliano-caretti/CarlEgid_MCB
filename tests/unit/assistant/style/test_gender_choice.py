"""
The gender CarlEgid uses about herself, chosen in the interface (the owner's request 2026-10-23: Masculine, Feminine,
Neutral-machine at the first start; his own is feminine): saved in <data_dir>/assistant_identity.json, laid over the
configuration at start and at once; feminine switches the Italian agreement fix on; no file = the configuration.
"""

from __future__ import annotations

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
def test_a_choice_is_saved_applied_and_loaded_at_start(tmp_path, gender):
    settings = _settings(tmp_path)
    gender_choice.save(tmp_path, settings.agent, gender)
    assert settings.agent.assistant_gender == gender
    assert settings.agent.gender_agreement_fix is (gender == "feminine")
    fresh = _settings(tmp_path)
    assert gender_choice.load_saved(fresh) and fresh.agent.assistant_gender == gender
    assert gender_line(SimpleNamespace(settings=fresh)) == GENDER_LINES[gender]
    assert (tmp_path / gender_choice.FILE_NAME).stat().st_mode & 0o077 == 0        # 0600


def test_an_unknown_value_is_refused_and_a_broken_file_ignored(tmp_path):
    with pytest.raises(ValueError):
        gender_choice.save(tmp_path, _settings(tmp_path).agent, "robot")
    (tmp_path / gender_choice.FILE_NAME).write_text("{not json", encoding="utf-8")
    settings = _settings(tmp_path, "masculine")
    assert gender_choice.load_saved(settings) is False and settings.agent.assistant_gender == "masculine"


def test_the_machine_line_asks_for_no_gendered_self_words():
    assert "without a grammatical gender" in GENDER_LINES["machine"] and "ho finito" in GENDER_LINES["machine"]
    assert gender_line(SimpleNamespace(settings=_settings(None, "neutral"))) == ""          # neutral: as before


def test_the_route_reads_and_saves(services, tmp_path):
    import asyncio

    from engine.api.routes.system import identity

    services.settings.paths.data_dir = tmp_path
    assert asyncio.run(identity.get_gender(services))["chosen"] is False
    saved = asyncio.run(identity.set_gender(identity.GenderBody(gender="machine"), services))
    assert saved == {"gender": "machine", "chosen": True, "choices": list(gender_choice.CHOICES)}
