"""
The key of the OpenAI-compatible API moves from the configuration to the secrets store (data/secrets/openai_api_key):
the value is never lost (settings.local.yaml keeps the old line commented, settings.yaml is backed up in the protected
folder first), a key already stored is never overwritten, and the /v1 routes and the client configurations read the
stored key.
"""

from __future__ import annotations

import os
import stat
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from engine.integrations.openai_api_key import (KEY_ENV_VAR, effective_api_key, key_store, migrate_api_key)

KEY = "sk-carlegid-0123456789abcdef"

SHARED = """server:
  engine_port: 8771
integrations:
  openai_api:                          # OpenAI-compatible API
    api_key: "{key}"                        # when set, clients must send it
    agent_model: ""
  telegram:
    api_key: "not-this-one"
"""


@pytest.fixture(autouse=True)
def no_env(monkeypatch):
    monkeypatch.delenv(KEY_ENV_VAR, raising=False)
    monkeypatch.delenv("CARLEGID_LOCAL_CONFIG", raising=False)


def make(tmp_path: Path, key: str) -> SimpleNamespace:
    return SimpleNamespace(paths=SimpleNamespace(data_dir=tmp_path / "data"),
                           integrations={"openai_api": {"api_key": key}})


def test_key_in_local_file_moves_and_the_old_line_stays_commented(tmp_path):
    config = tmp_path / "settings.yaml"
    config.write_text(SHARED.format(key=""), encoding="utf-8")
    local = tmp_path / "settings.local.yaml"
    local.write_text(f"integrations:\n  openai_api:\n    api_key: {KEY}\n    computer_access: false\n", encoding="utf-8")
    settings = make(tmp_path, KEY)
    assert migrate_api_key(settings, config) == "moved"
    stored = key_store(settings).path
    assert stored.read_text() == KEY
    if os.name == "posix":
        assert stat.S_IMODE(stored.stat().st_mode) == 0o600
    text = local.read_text()
    assert f"# api_key: {KEY}" in text                               # the user's value is still in their file
    loaded = yaml.safe_load(text)
    assert "api_key" not in loaded["integrations"]["openai_api"]
    assert loaded["integrations"]["openai_api"]["computer_access"] is False
    assert config.read_text() == SHARED.format(key="")               # the shared file had no key: unchanged
    # Next start: nothing left in the configuration, the stored key is used
    assert migrate_api_key(make(tmp_path, ""), config) == "none"
    assert effective_api_key(make(tmp_path, "")) == KEY


def test_key_in_shared_file_moves_with_a_protected_backup(tmp_path):
    config = tmp_path / "settings.yaml"
    original = SHARED.format(key=KEY)
    config.write_text(original, encoding="utf-8")
    settings = make(tmp_path, KEY)
    assert migrate_api_key(settings, config) == "moved"
    loaded = yaml.safe_load(config.read_text())
    assert loaded["integrations"]["openai_api"]["api_key"] == ""
    assert loaded["integrations"]["telegram"]["api_key"] == "not-this-one"       # another section's key untouched
    assert KEY not in config.read_text()
    backup = key_store(settings).path.parent / "settings.yaml.before-key-move"
    assert backup.read_text() == original
    assert effective_api_key(make(tmp_path, "")) == KEY


def test_a_different_stored_key_is_never_overwritten(tmp_path):
    config = tmp_path / "settings.yaml"
    config.write_text(SHARED.format(key=KEY), encoding="utf-8")
    settings = make(tmp_path, KEY)
    key_store(settings).save("sk-already-stored-key")
    assert migrate_api_key(settings, config) == "kept"
    assert key_store(settings).path.read_text() == "sk-already-stored-key"
    assert KEY in config.read_text()                                  # nothing taken out
    assert effective_api_key(settings) == "sk-already-stored-key"


def test_environment_variable_wins(tmp_path, monkeypatch):
    monkeypatch.setenv(KEY_ENV_VAR, "sk-from-env")
    assert effective_api_key(make(tmp_path, KEY)) == "sk-from-env"


def test_without_store_the_configuration_key_still_works(tmp_path):
    assert effective_api_key(make(tmp_path, KEY)) == KEY
    assert effective_api_key(SimpleNamespace(integrations={"openai_api": {"api_key": KEY}})) == KEY
    assert migrate_api_key(make(tmp_path, ""), tmp_path / "settings.yaml") == "none"
    assert not (tmp_path / "data" / "secrets").exists()


def test_unparseable_layout_leaves_the_files_alone(tmp_path):
    config = tmp_path / "settings.yaml"
    flow = f'integrations: {{openai_api: {{api_key: "{KEY}"}}}}\n'
    config.write_text(flow, encoding="utf-8")
    settings = make(tmp_path, KEY)
    assert migrate_api_key(settings, config) == "moved"              # stored...
    assert config.read_text() == flow                                 # ...but the file is not touched


def test_v1_routes_accept_the_stored_key(services, tmp_path):
    from fastapi import HTTPException

    from engine.api.compat.common import check_api_key

    key_store(services.settings).save(KEY)
    try:
        def request(header: str):
            return SimpleNamespace(headers={"authorization": header, "content-type": "application/json"},
                                   method="POST", state=SimpleNamespace(), client=SimpleNamespace(host="127.0.0.1"))

        assert check_api_key(request(f"Bearer {KEY}"), services) is None
        with pytest.raises(HTTPException):
            check_api_key(request("Bearer wrong"), services)
    finally:
        key_store(services.settings).delete()


def test_client_configs_use_the_stored_key(services):
    from engine.integrations.client_configs import client_configs

    key_store(services.settings).save(KEY)
    try:
        configs = client_configs(services.settings)
        assert configs["key_set"] and configs["key_masked"].endswith(KEY[-4:])
        assert KEY not in str(configs["clients"])
        assert KEY in str(client_configs(services.settings, reveal=True)["clients"])
    finally:
        key_store(services.settings).delete()
