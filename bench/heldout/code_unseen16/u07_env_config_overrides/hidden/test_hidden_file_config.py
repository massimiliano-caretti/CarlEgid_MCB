import os
import subprocess
import sys
from pathlib import Path

import pytest

from mailrelay.config import ConfigError, load
from mailrelay.defaults import DEFAULTS

ROOT = Path(__file__).resolve().parents[1]


def clean_env():
    return {key: value for key, value in os.environ.items() if not key.startswith("MAILRELAY_")}


def test_defaults_untouched(monkeypatch):
    for key in list(os.environ):
        if key.startswith("MAILRELAY_"):
            monkeypatch.delenv(key)
    settings = load()
    assert settings == DEFAULTS and settings is not DEFAULTS
    settings["server"]["port"] = 1
    assert DEFAULTS["server"]["port"] == 8025


def test_file_errors(tmp_path):
    path = tmp_path / "c.toml"
    path.write_text("[server]\ndebug = 1\n")
    with pytest.raises(ConfigError):
        load(path)
    path.write_text("[queue]\nsize = 1\n")
    with pytest.raises(ConfigError):
        load(path)


def test_show_with_file(tmp_path):
    path = tmp_path / "c.toml"
    path.write_text("[server]\nport = 2600\n")
    env = {**clean_env(), "PYTHONPATH": str(ROOT)}
    result = subprocess.run([sys.executable, "-m", "mailrelay", "show", "--config", str(path)], cwd=tmp_path,
                            env=env, capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stderr
    lines = result.stdout.splitlines()
    assert "server.port = 2600" in lines and "smtp.timeout = 10.0" in lines and "server.debug = False" in lines
