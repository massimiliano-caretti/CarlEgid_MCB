import os
import subprocess
import sys
from pathlib import Path

import pytest

from mailrelay.config import ConfigError, load

ROOT = Path(__file__).resolve().parents[1]


def test_env_overrides_file_and_defaults(tmp_path):
    path = tmp_path / "c.toml"
    path.write_text('[server]\nport = 2525\n[smtp]\nrelay = "mx.file"\n')
    settings = load(path, environ={"MAILRELAY_SERVER__PORT": "9000", "MAILRELAY_SMTP__TIMEOUT": "2.5",
                                   "MAILRELAY_SPOOL__PATH": "/var/spool/mr", "HOME": "/root"})
    assert settings["server"]["port"] == 9000 and type(settings["server"]["port"]) is int
    assert settings["smtp"]["timeout"] == 2.5
    assert settings["smtp"]["relay"] == "mx.file"
    assert settings["spool"]["path"] == "/var/spool/mr"
    assert settings["smtp"]["retries"] == 3


@pytest.mark.parametrize("text, expected", [("true", True), ("FALSE", False), ("Yes", True), ("no", False),
                                            ("1", True), ("0", False)])
def test_bool_words(text, expected):
    settings = load(environ={"MAILRELAY_SERVER__DEBUG": text, "MAILRELAY_SMTP__STARTTLS": text})
    assert settings["server"]["debug"] is expected and settings["smtp"]["starttls"] is expected


def test_int_given_to_float_setting():
    assert load(environ={"MAILRELAY_SMTP__TIMEOUT": "7"})["smtp"]["timeout"] == 7.0


@pytest.mark.parametrize("name, value", [("MAILRELAY_SERVER__PORT", "eighty"), ("MAILRELAY_SERVER__DEBUG", "maybe"),
                                         ("MAILRELAY_SMTP__TIMEOUT", "fast"), ("MAILRELAY_SMTP__SPEED", "3"),
                                         ("MAILRELAY_QUEUE__SIZE", "3")])
def test_bad_variables(name, value):
    with pytest.raises(ConfigError) as error:
        load(environ={name: value})
    assert name in str(error.value)


def test_unrelated_variables_ignored():
    settings = load(environ={"MAILRELAY_HOME": "/opt/mr", "PATH": "/bin", "OTHER_SMTP__TIMEOUT": "1"})
    assert settings == load(environ={})


def test_default_is_process_environment(monkeypatch):
    monkeypatch.setenv("MAILRELAY_SMTP__RETRIES", "9")
    assert load()["smtp"]["retries"] == 9


def test_show_prints_override(tmp_path):
    env = {**os.environ, "PYTHONPATH": str(ROOT), "MAILRELAY_SMTP__RELAY": "relay.env"}
    result = subprocess.run([sys.executable, "-m", "mailrelay", "show"], cwd=tmp_path, env=env, capture_output=True,
                            text=True, timeout=60)
    assert result.returncode == 0, result.stderr
    assert "smtp.relay = 'relay.env'" in result.stdout.splitlines()
