"""carlegid_client finds an HTTPS engine, trusts CarlEgid's local authority and signs in (2026-11-06: the engine
serves HTTPS only and every chat belongs to its account)."""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from carlegid_client import CarlEgidClient, CarlEgidError  # noqa: E402
from carlegid_client import client as client_module  # noqa: E402

pytestmark = pytest.mark.skipif(shutil.which("openssl") is None, reason="openssl is needed")


@pytest.fixture
def engine(tmp_path):
    from tests.clients.local_engine_fake import Engine

    found = Engine(tmp_path / "engine_tls", totp=True)
    yield found
    found.close()


def test_the_engine_is_found_over_https_and_verified_with_the_pinned_authority(engine, tmp_path, monkeypatch):
    monkeypatch.setattr(client_module, "LOCAL_URLS", (engine.url, engine.url.replace("https", "http")))
    monkeypatch.delenv("CARLEGID_URL", raising=False)
    client = CarlEgidClient(config_dir=tmp_path / "cfg")
    assert client.base_url == engine.url and client.health() == {"engine": "ok"}
    assert (tmp_path / "cfg" / "authority.pem").read_text() == engine.ca.read_text() and client._ssl.check_hostname


def test_an_explicit_authority_file_is_used_as_given(engine, tmp_path):
    client = CarlEgidClient(engine.url, ca_file=engine.ca, config_dir=tmp_path / "cfg")
    assert client.health() == {"engine": "ok"} and not (tmp_path / "cfg" / "authority.pem").exists()


def test_login_with_the_code_then_the_accounts_chats(engine, tmp_path, monkeypatch):
    from tests.clients.local_engine_fake import TOKEN

    monkeypatch.delenv("CARLEGID_TOKEN", raising=False)
    client = CarlEgidClient(engine.url, config_dir=tmp_path / "cfg")
    assert client.conversations() == []
    assert client.login("alex.example", "secret") == {"totp_required": True} and client.token is None
    assert client.login("alex.example", "secret", "123456")["token"] == TOKEN
    assert client.conversations() == [{"id": "c1"}]
    client.logout()
    assert client.token is None
    with pytest.raises(CarlEgidError) as refused:
        client.login("alex.example", "wrong")
    assert refused.value.status == 401
