"""
SR26-38: the Security status (engine/maintenance/security_status.py). Every line in each of its states with the
evidence faked where this computer decides (the sandbox's cached self-test, the disk, the trap, the signature), the
four states off / unavailable / unknown / failed kept apart from OK, a line that raises reads unknown without hiding
the others, no secret value anywhere in the answer (a sealed credential, the backup passphrase, the local proof key),
and the background checks (self-test + audit checkpoint) switched off by safety.security_self_checks.
"""

from __future__ import annotations

import json
import time
from types import SimpleNamespace

import pytest

from engine.maintenance import security_status as status_module
from engine.sandbox.core import self_test

SECRET_TOKEN, SECRET_PASSPHRASE = "fake-token-sr38-never-shown", "fake-passphrase-sr38-never-shown"


def _lines(isolated_settings, database=None, proof=None, user_id=None, root=None):
    found = status_module.status(isolated_settings, database, proof, user_id, root or status_module.ROOT)
    return {line["id"]: line for line in found["lines"]}, found


def _cache(isolated_settings, state, **extra):
    self_test._cache["result"] = {"state": state, "reason": "", "backend": "bubblewrap", "checks": {},
                                  "key": self_test.config_key(isolated_settings.agent), "checked_at": time.time(),
                                  "duration_ms": 70, **extra}


@pytest.mark.parametrize("state, expected", [("working", "ok"), ("degraded", "failed"), ("unsupported", "unavailable"),
                                             ("unknown", "unknown"), ("off", "off")])
def test_the_sandbox_line_follows_its_self_test(isolated_settings, state, expected):
    _cache(isolated_settings, state)
    assert status_module.sandbox_line(isolated_settings)["state"] == expected


def test_the_sandbox_line_needs_current_evidence(isolated_settings):
    self_test.forget()
    assert status_module.sandbox_line(isolated_settings)["reason"] == "not_run"
    _cache(isolated_settings, "working", checked_at=time.time() - status_module.STALE_AFTER_S - 1)
    assert status_module.sandbox_line(isolated_settings)["reason"] == "stale"
    _cache(isolated_settings, "working")
    isolated_settings.agent.sandbox_seccomp = not isolated_settings.agent.sandbox_seccomp
    line = status_module.sandbox_line(isolated_settings)
    assert line["state"] == "unknown" and line["reason"] == "stale"
    assert set(line["data"]["configured"]) == {"profile", "backend", "seccomp"}
    self_test.forget()


def test_local_proof_seal_and_backups_in_each_state(isolated_settings, monkeypatch, tmp_path):
    server = isolated_settings.server
    assert status_module.local_proof_line(isolated_settings)["state"] == "off"
    proof = SimpleNamespace(required=True, has_key=False)
    assert status_module.local_proof_line(isolated_settings, proof)["state"] == "failed"
    assert status_module.local_proof_line(isolated_settings, SimpleNamespace(required=True, has_key=True))["state"] == "ok"
    server.local_owner_proof = "off"
    assert status_module.local_proof_line(isolated_settings)["reason"] == "off"

    monkeypatch.setenv("CARLEGID_SECRETS_KEY_FILE", str(tmp_path / "keys" / "secrets.key"))
    secrets = isolated_settings.paths.data_dir / "secrets"
    secrets.mkdir(exist_ok=True)
    isolated_settings.safety.seal_secrets = False
    assert status_module.seal_line(isolated_settings)["state"] == "off"
    from engine.core.platform import secret_seal
    (secrets / "bot_token").write_text(secret_seal.seal("bot_token", SECRET_TOKEN))
    isolated_settings.safety.seal_secrets = True
    line = status_module.seal_line(isolated_settings)
    assert line["state"] == "ok" and line["data"]["sealed_files"] == 1
    secret_seal.key_path().unlink()
    assert status_module.seal_line(isolated_settings)["reason"] == "key_missing"

    isolated_settings.backup.encrypt = False
    assert status_module.backup_line(isolated_settings)["state"] == "off"
    isolated_settings.backup.encrypt = True
    monkeypatch.delenv(isolated_settings.backup.passphrase_env_var, raising=False)
    isolated_settings.backup.passphrase_file = ""
    assert status_module.backup_line(isolated_settings)["state"] == "failed"
    monkeypatch.setenv(isolated_settings.backup.passphrase_env_var, SECRET_PASSPHRASE)
    line = status_module.backup_line(isolated_settings)
    assert line["state"] == "ok" and line["data"]["source"] == "env"


def test_disk_private_files_signature_web_and_trap(isolated_settings, monkeypatch, tmp_path):
    from engine.app import release_signature
    from engine.core.platform import net_block
    from engine.maintenance import disk_encryption

    for found, expected in (("encrypted", "ok"), ("not_encrypted", "off"), ("unknown", "unknown")):
        monkeypatch.setattr(disk_encryption, "state", lambda folder, found=found: {
            "state": found, "method": "", "device": "/dev/x", "reason": ""})
        assert status_module.disk_line(isolated_settings)["state"] == expected

    data = isolated_settings.paths.data_dir
    data.chmod(0o775)
    line = status_module.private_line(isolated_settings)
    assert line["state"] == "failed" and line["data"]["changes"][0]["target"] == "0700"
    data.chmod(0o700)
    assert status_module.private_line(isolated_settings)["state"] in ("ok", "failed")   # the database's own mode

    assert status_module.signature_line(tmp_path)["state"] == "off"                    # no allowed_signers file
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "allowed_signers").write_text("carlegid-release ssh-ed25519 AAAAC3Nza key\n")
    for verdict, expected in (({"verified": True, "reason": "verified"}, "ok"),
                              ({"verified": False, "reason": "unsigned"}, "failed"),
                              ({"verified": False, "reason": "error"}, "unknown")):
        monkeypatch.setattr(release_signature, "verify", lambda root, commit, verdict=verdict: verdict)
        assert status_module.signature_line(tmp_path)["state"] == expected

    monkeypatch.setattr(net_block, "blocked_for", lambda user: True)
    assert status_module.web_line(None)["state"] == "ok"
    monkeypatch.setattr(net_block, "blocked_for", lambda user: False)
    assert status_module.web_line(None)["state"] == "off"
    from engine.sandbox.network import trap
    monkeypatch.setattr(net_block, "_trap", ["engine.sandbox.network.trap"])
    monkeypatch.setattr(trap, "available", lambda: False)
    assert status_module.trap_line(None)["state"] == "unavailable"
    monkeypatch.setattr(trap, "available", lambda: True)
    assert status_module.trap_line(None)["state"] == "ok"
    monkeypatch.setattr(net_block, "_trap", [None])
    assert status_module.trap_line(None)["state"] == "off"


def test_the_whole_status_never_carries_a_secret_and_one_broken_line_hides_nothing(services, monkeypatch, tmp_path):
    settings = services.settings
    monkeypatch.setenv("CARLEGID_SECRETS_KEY_FILE", str(tmp_path / "keys" / "secrets.key"))
    (settings.paths.data_dir / "secrets").mkdir(exist_ok=True)
    (settings.paths.data_dir / "secrets" / "bot_token").write_text(SECRET_TOKEN)
    settings.backup.encrypt = True
    monkeypatch.setenv(settings.backup.passphrase_env_var, SECRET_PASSPHRASE)
    monkeypatch.setattr(status_module, "disk_line", lambda settings: 1 / 0)
    lines, found = _lines(settings, services.database, SimpleNamespace(required=True, has_key=True), None)
    assert list(lines) == ["sandbox", "local_proof", "seal", "backups", "disk", "private_files", "signature", "web",
                           "trap", "audit"]
    assert lines["disk"]["state"] == "unknown" and lines["disk"]["reason"] == "error:ZeroDivisionError"
    assert lines["audit"]["state"] == "ok" and lines["backups"]["state"] == "ok"
    assert all(line["state"] in status_module.STATES for line in lines.values())
    assert sum(found["counts"].values()) == 10
    text = json.dumps(found)
    assert SECRET_TOKEN not in text and SECRET_PASSPHRASE not in text


def test_the_background_checks_run_the_self_test_and_the_checkpoint_unless_switched_off(services, monkeypatch):
    ran = []
    monkeypatch.setattr(self_test, "run", lambda agent: ran.append("sandbox") or {"state": "working"})
    from engine.maintenance import audit_checkpoint
    monkeypatch.setattr(audit_checkpoint, "check", lambda database: ran.append("audit") or {"state": "ok"})
    assert status_module.background_checks(services.settings, services.database) == {"sandbox": "working",
                                                                                      "audit": "ok"}
    services.settings.safety.security_self_checks = False
    assert status_module.background_checks(services.settings, services.database) == {"skipped": True}
    assert ran == ["sandbox", "audit"]
