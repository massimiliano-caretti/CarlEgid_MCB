import inspect
import tomllib
from pathlib import Path

import pytest

import weatherapp.config as config_module
from weatherapp.config import AppConfig, load_config

ROOT = Path(__file__).resolve().parents[1]


def test_files_migrated():
    assert not (ROOT / "settings.ini").exists()
    data = tomllib.loads((ROOT / "settings.toml").read_text(encoding="utf-8"))
    flat = data.get("weather", data)
    assert flat["cities"] == ["Torino", "Milano", "Bologna"]
    assert flat["timeout_s"] == 8 and flat["cache_enabled"] is True


def test_load_project_settings():
    config = load_config(ROOT / "settings.toml")
    assert config == AppConfig("https://api.example.invalid/v2/forecast", 8, "metric", ["Torino", "Milano", "Bologna"], True)


def test_default_path(monkeypatch):
    monkeypatch.chdir(ROOT)
    assert load_config().timeout_s == 8


def test_defaults_for_missing_keys(tmp_path):
    path = tmp_path / "s.toml"
    path.write_text('[weather]\nunits = "imperial"\n', encoding="utf-8")
    config = load_config(path)
    assert config == AppConfig(units="imperial")


def test_no_configparser():
    source = inspect.getsource(config_module)
    assert "configparser" not in source and "tomllib" in source


def test_missing_file(tmp_path):
    with pytest.raises(FileNotFoundError):
        load_config(tmp_path / "nope.toml")
