"""
The legacy profile sections friend: and personality: are gone from the settings. A settings.local.yaml that still holds
them (an installation updated from an earlier version) starts as before: they are ignored, never a ValueError. The
switches that moved out of personality: keep their default, off.
"""

from __future__ import annotations

import dataclasses
import shutil

from engine.core.settings import PROJECT_ROOT
from engine.core.settings.config_files import load_raw_config
from engine.core.settings.loading import _build_settings
from engine.core.settings.root import Settings

OLD_OVERLAY = """
friend:
  enabled: true
  model: qwen3.5:9b
  data_dir: /somewhere/else
personality:
  tick_s: 30
  situation_model: true
  irony_context: true
  correction_languages: {fr: true}
  reading: {model: claude-x@anthropic}
"""


def test_an_overlay_with_the_old_sections_loads(tmp_path):
    config = tmp_path / "settings.yaml"
    shutil.copy(PROJECT_ROOT / "config" / "settings.yaml", config)
    (tmp_path / "settings.local.yaml").write_text(OLD_OVERLAY, encoding="utf-8")
    settings = _build_settings(load_raw_config(config))
    assert not hasattr(settings, "friend") and not hasattr(settings, "personality")
    assert settings.presence.irony_context is False and settings.virtual_context.situation_model is False
    assert settings.agent.correction_languages == []


def test_the_sections_are_gone_and_the_moved_switches_are_off():
    names = {item.name for item in dataclasses.fields(Settings)}
    assert not {"friend", "personality"} & names
    from engine.core.settings.agent import AgentSettings
    from engine.core.settings.everyday import PresenceSettings
    from engine.core.settings.models import VirtualContextSettings

    presence = PresenceSettings()
    assert not any(getattr(presence, name) for name in
                   ("irony_context", "irony_expectation", "irony_sarcasm", "irony_echo"))
    assert VirtualContextSettings().situation_model is False and AgentSettings().correction_languages == []
