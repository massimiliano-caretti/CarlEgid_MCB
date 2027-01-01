import pytest

from mailrelay.config import ConfigError, load


def test_defaults():
    assert load()["smtp"]["timeout"] == 10.0


def test_file(tmp_path):
    path = tmp_path / "c.toml"
    path.write_text('[smtp]\ntimeout = 3\nrelay = "mx"\n')
    settings = load(path)
    assert settings["smtp"]["timeout"] == 3.0 and settings["smtp"]["relay"] == "mx"
    assert settings["server"]["port"] == 8025


def test_unknown_key(tmp_path):
    path = tmp_path / "c.toml"
    path.write_text("[smtp]\nspeed = 3\n")
    with pytest.raises(ConfigError):
        load(path)
