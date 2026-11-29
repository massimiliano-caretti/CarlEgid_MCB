"""
The doctor's security checks (engine/maintenance/doctor_security.py, 2026-11-28): Ollama listening on every address
(it has no password) warns, on this computer only is OK; LAN access with open sign-up warns; a secret file readable by
others warns; unencrypted backups are told.
"""

from __future__ import annotations

import os
from types import SimpleNamespace

import pytest

from engine.maintenance import doctor_security as security


def _services(tmp_path, **server):
    base = {"lan_access": False, "remote_registration": True, "registration_invites": False}
    return SimpleNamespace(settings=SimpleNamespace(server=SimpleNamespace(**{**base, **server}),
                                                    paths=SimpleNamespace(data_dir=str(tmp_path)),
                                                    backup=SimpleNamespace(encrypt=False)))


def test_ollama_on_every_address_warns(monkeypatch):
    psutil = pytest.importorskip("psutil")

    def connections(ip):
        return lambda kind="tcp": [SimpleNamespace(status=psutil.CONN_LISTEN, laddr=SimpleNamespace(ip=ip, port=11434))]
    monkeypatch.setattr(psutil, "net_connections", connections("0.0.0.0"))
    assert security.ollama_exposure()["status"] == "warn"
    monkeypatch.setattr(psutil, "net_connections", connections("127.0.0.1"))
    assert security.ollama_exposure()["status"] == "ok"


def test_open_sign_up_secret_files_and_backups(tmp_path):
    assert security.open_sign_up(_services(tmp_path))["status"] == "ok"
    assert security.open_sign_up(_services(tmp_path, lan_access=True))["status"] == "warn"
    assert security.open_sign_up(_services(tmp_path, lan_access=True, registration_invites=True))["status"] == "ok"
    (tmp_path / "secrets").mkdir()
    secret = tmp_path / "secrets" / "telegram.token"
    secret.write_text("x")
    os.chmod(secret, 0o600)
    assert security.secret_files(_services(tmp_path))["status"] == "ok"
    os.chmod(secret, 0o644)
    assert security.secret_files(_services(tmp_path))["status"] == "warn"
    assert security.backup_encryption(_services(tmp_path))["status"] == "info"
    assert {c["id"] for c in security.security_checks(_services(tmp_path))} >= {"open_sign_up", "secret_files"}
