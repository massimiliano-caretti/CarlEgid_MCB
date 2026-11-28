"""The CLI finds an HTTPS engine, trusts CarlEgid's local authority and signs in (live 2026-11-06: the engine serves
HTTPS only and every chat belongs to its account; the CLI asked http:// and saw no chat)."""

from __future__ import annotations

import io
import json
import shutil
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

CLI_DIR = Path(__file__).resolve().parents[2] / "integrations" / "cli"
sys.path.insert(0, str(CLI_DIR))

from carlegid_cli import account, client as client_module, local_tls  # noqa: E402
from tests.clients.local_engine_fake import TOKEN, Engine  # noqa: E402

pytestmark = pytest.mark.skipif(shutil.which("openssl") is None, reason="openssl is needed")


@pytest.fixture
def engine(tmp_path):
    found = Engine(tmp_path / "engine_tls")
    yield found
    found.close()


@pytest.fixture
def config(tmp_path, monkeypatch):
    path = tmp_path / "cfg" / "cli.json"
    monkeypatch.setattr(client_module, "CLI_CONFIG", path)
    monkeypatch.setenv("CARLEGID_HOME", str(tmp_path / "no_engine_here"))
    monkeypatch.delenv("CARLEGID_TOKEN", raising=False)
    monkeypatch.delenv("CARLEGID_ENGINE_URL", raising=False)
    return path


def test_the_authority_is_pinned_once_from_the_loopback_and_then_verified(engine, config):
    first = client_module.EngineClient(engine.url)
    assert first.get("/api/health") == {"engine": "ok"}
    pinned = config.parent / "authority.pem"
    assert pinned.read_text() == engine.ca.read_text() and oct(pinned.stat().st_mode & 0o777) == "0o600"
    assert first._ssl.check_hostname                       # verified, not "accept anything"
    served = [item["path"] for item in engine.seen].count("/api/tls/authority.crt")
    client_module.EngineClient(engine.url).get("/api/health")
    assert [item["path"] for item in engine.seen].count("/api/tls/authority.crt") == served      # pinned: kept


def test_a_wrong_pinned_authority_is_pinned_again_once(engine, config, tmp_path):
    other = Engine(tmp_path / "other_tls")
    try:
        config.parent.mkdir(parents=True)
        (config.parent / "authority.pem").write_text(other.ca.read_text())       # an authority made anew since
        assert client_module.EngineClient(engine.url).get("/api/health") == {"engine": "ok"}
        assert (config.parent / "authority.pem").read_text() == engine.ca.read_text()
    finally:
        other.close()


def test_a_remote_host_is_always_verified(tmp_path):
    made = local_tls.context("https://192.168.1.20:8780", tmp_path, None)
    assert made.verify_mode.name == "CERT_REQUIRED" and made.check_hostname


def test_the_scheme_the_engine_serves_is_detected(engine, config):
    http_url = engine.url.replace("https://", "http://")
    assert local_tls.detect(local_tls.alternatives(http_url), config.parent) == engine.url


def test_login_with_the_code_keeps_the_token_private_and_shows_the_account(config, tmp_path):
    secure = Engine(tmp_path / "totp_tls", totp=True)
    try:
        out, err = io.StringIO(), io.StringIO()
        answers = iter(["secret", "123456"])
        code = account.cmd_account(SimpleNamespace(command="login", username="alex.example",
                                                   engine=secure.url), out, err,
                                   ask=lambda _: "", ask_secret=lambda _: next(answers))
        assert code == 0 and "Alex Example" in out.getvalue()
        assert TOKEN not in out.getvalue() + err.getvalue()                     # never printed
        assert json.loads(config.read_text())["token"] == TOKEN and oct(config.stat().st_mode & 0o777) == "0o600"
        assert client_module.EngineClient(secure.url, token=client_module.default_token()).list_conversations() \
            == [{"id": "c1"}]                                                    # the account's own chats
        out = io.StringIO()
        assert account.cmd_account(SimpleNamespace(command="logout", engine=secure.url), out, io.StringIO()) == 0
        assert "token" not in json.loads(config.read_text())
        assert secure.seen[-1] == {"path": "/api/auth/logout", "body": {}, "authorization": f"Bearer {TOKEN}"}
    finally:
        secure.close()


def test_a_wrong_password_is_refused_and_nothing_is_saved(engine, config):
    err = io.StringIO()
    code = account.cmd_account(SimpleNamespace(command="login", username="x", engine=engine.url), io.StringIO(), err,
                               ask=lambda _: "", ask_secret=lambda _: "wrong")
    assert code == 1 and "Wrong" in err.getvalue() and not config.exists()


def test_the_local_overlay_of_the_settings_is_read(tmp_path):
    settings = tmp_path / "settings.yaml"
    settings.write_text("server:\n  engine_port: 8780\n  lan_access: false\n")
    (tmp_path / "settings.local.yaml").write_text("server:\n  lan_access: true\n")
    assert client_module.engine_url_from_settings(settings) == "https://127.0.0.1:8780"
