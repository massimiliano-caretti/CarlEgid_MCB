"""
FEAT-22 scripts/launch/pgvector_local.py without Docker: the container listens on the loopback only, runs as the
user, is never pulled, gets its password from a 600 file (never on the command line, never in the settings block),
and the reserved ports 8770-8779 are refused.
"""

from __future__ import annotations

import os
import stat

import pytest

from tests.support.script_folders import add_script_folders

add_script_folders("launch")
import pgvector_local  # noqa: E402


def test_the_server_command_is_loopback_only_as_the_user_and_never_pulls(tmp_path):
    command = pgvector_local.run_command("carlegid-pgvector", 8805, tmp_path)
    joined = " ".join(command)
    assert "-p 127.0.0.1:8805:5432" in joined and "0.0.0.0" not in joined
    assert command[command.index("--pull") + 1] == "never"
    assert command[command.index("--user") + 1] == f"{os.getuid()}:{os.getgid()}"
    assert f"{tmp_path / 'pgvector' / 'password'}:/run/carlegid/password:ro" in command
    assert "POSTGRES_PASSWORD_FILE=/run/carlegid/password" in command
    assert not any(part.startswith("POSTGRES_PASSWORD=") for part in command)
    assert command[-1] == pgvector_local.IMAGE


def test_the_password_is_made_once_in_a_private_file(tmp_path):
    secret = pgvector_local.password_file(tmp_path)
    assert pgvector_local.ensure_password(secret) is True
    first = secret.read_text()
    assert pgvector_local.ensure_password(secret) is False and secret.read_text() == first   # never replaced
    assert stat.S_IMODE(secret.stat().st_mode) == 0o600 and stat.S_IMODE(secret.parent.stat().st_mode) == 0o700
    assert len(first.strip()) >= 40
    block = pgvector_local.settings_block()
    assert first.strip() not in block and "password_file" in block and "@127.0.0.1:8805/" in block


def test_the_reserved_ports_are_refused(capsys):
    with pytest.raises(SystemExit):
        pgvector_local.main(["--settings", "--port", "8775"])
    assert "reserved" in capsys.readouterr().err
