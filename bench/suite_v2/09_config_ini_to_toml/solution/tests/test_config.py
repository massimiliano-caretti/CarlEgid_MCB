from pathlib import Path

from weatherapp.config import load_config

ROOT = Path(__file__).resolve().parents[1]


def test_project_settings():
    config = load_config(ROOT / "settings.toml")
    assert config.cities == ["Torino", "Milano", "Bologna"]
    assert config.timeout_s == 8 and config.cache_enabled is True
