"""
Security review gap #8 (2026-11-28) with the owner's switch, off by default (safety.seal_secrets, Settings > Backups,
GET / PUT /api/secrets/sealing): on, the secrets of <data>/secrets are sealed at rest (engine/core/platform/
secret_seal.py) under a key kept outside the data folder; off, they are written in clear as before and a sealed one is
read and written back in clear; switching converts every file at once; a sealed value moved to another file name, or
read with another key, does not open.
"""

from __future__ import annotations

import stat

import pytest

from engine.core.platform import secret_seal
from tests.unit.api.test_web_contracts_owner_devices import _client, _ok


@pytest.fixture()
def key_file(tmp_path, monkeypatch):
    path = tmp_path / "config" / "secrets.key"
    monkeypatch.setenv("CARLEGID_SECRETS_KEY_FILE", str(path))
    return path


def test_a_sealed_value_opens_only_under_its_name_and_key(key_file):
    sealed = secret_seal.seal("telegram.token", "123:abc")
    assert secret_seal.is_sealed(sealed) and "123:abc" not in sealed
    assert stat.S_IMODE(key_file.stat().st_mode) == 0o600
    assert secret_seal.unseal("telegram.token", sealed) == "123:abc"
    assert secret_seal.unseal("other.token", sealed) is None                # moved under another name
    key_file.unlink()
    assert secret_seal.unseal("telegram.token", sealed) is None             # the key is gone: never guessed
    secret_seal.seal("x", "y")                                              # a new key is made...
    assert secret_seal.unseal("telegram.token", sealed) is None             # ...and the old value stays closed


def test_the_store_follows_the_switch_both_ways(key_file, tmp_path, monkeypatch):
    from engine.integrations.channels.common import SecretStore

    monkeypatch.delenv("CARLEGID_TEST_TOKEN", raising=False)
    store = SecretStore(tmp_path / "secrets", "bot.token", "CARLEGID_TEST_TOKEN")
    monkeypatch.setattr(secret_seal, "enabled", lambda: False)              # the default: in clear, as before
    store.save("secret-value-1")
    assert store.path.read_text() == "secret-value-1" and store.token() == "secret-value-1"

    monkeypatch.setattr(secret_seal, "enabled", lambda: True)               # switched on
    assert store.token() == "secret-value-1" and secret_seal.is_sealed(store.path.read_text())
    store.save("secret-value-2")
    assert "secret-value-2" not in store.path.read_text() and store.stored() == "secret-value-2"

    monkeypatch.setattr(secret_seal, "enabled", lambda: False)              # switched off again: back in clear
    assert store.token() == "secret-value-2" and store.path.read_text() == "secret-value-2"
    monkeypatch.setenv("CARLEGID_TEST_TOKEN", "from-env")
    assert store.token() == "from-env" and store.stored() == "secret-value-2"   # the environment still wins


def test_the_switch_is_off_by_default_and_converts_every_file(isolated_settings, tmp_path, monkeypatch):
    monkeypatch.setenv("CARLEGID_SECRETS_KEY_FILE", str(tmp_path / "secrets.key"))
    with _client() as client:
        services = client.app.state.services
        folder = services.settings.paths.data_dir / "secrets"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "a.token").write_text("alpha")
        (folder / "b.token").write_text("beta")
        state = _ok(client.get("/api/secrets/sealing"))
        assert state["enabled"] is False and state["key_path"].endswith("secrets.key")
        local = tmp_path / "settings.local.yaml"
        monkeypatch.setattr("engine.api.routes.system.invites._settings_file", lambda: local)
        on = _ok(client.put("/api/secrets/sealing", json={"enabled": True}))
        assert on["enabled"] is True and on["changed"] == 2 and on["key_exists"] is True
        assert all(secret_seal.is_sealed((folder / name).read_text()) for name in ("a.token", "b.token"))
        assert "seal_secrets: true" in local.read_text()
        off = _ok(client.put("/api/secrets/sealing", json={"enabled": False}))
        assert off["changed"] == 2 and (folder / "a.token").read_text() == "alpha"
