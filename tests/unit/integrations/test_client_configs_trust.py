"""The ready-to-paste client configurations tell how to trust CarlEgid's local authority over HTTPS (2026-11-06: the
engine serves HTTPS signed by its own authority; a client without it fails on the certificate)."""

from __future__ import annotations

from types import SimpleNamespace

from engine.integrations import client_configs as cc


def _settings(tmp_path, tls: bool):
    return SimpleNamespace(server=SimpleNamespace(tls_enabled=tls, engine_port=8780),
                           paths=SimpleNamespace(data_dir=tmp_path))


def test_each_client_gets_the_variable_it_reads_for_the_authority(tmp_path, monkeypatch):
    authority = tmp_path / "tls" / "authority" / "authority.pem"
    authority.parent.mkdir(parents=True)
    authority.write_text("-----BEGIN CERTIFICATE-----\nx\n-----END CERTIFICATE-----\n")
    monkeypatch.setattr("engine.integrations.openai_api_key.effective_api_key", lambda settings: "")
    report = cc.client_configs(_settings(tmp_path, True))
    clients = {client["id"]: client["text"] for client in report["clients"]}
    assert report["trust"]["authority"] == str(authority) and not report["tls_self_signed"]
    assert f"NODE_EXTRA_CA_CERTS={authority}" in clients["continue"]
    assert f"export NODE_EXTRA_CA_CERTS={authority}" in clients["claude_code"]
    assert f"SSL_CERT_FILE={authority}" in clients["codex"] and f"SSL_CERT_FILE={authority}" in clients["aider"]
    assert report["base_url"].startswith("https://")


def test_over_http_or_without_an_authority_nothing_is_added(tmp_path, monkeypatch):
    monkeypatch.setattr("engine.integrations.openai_api_key.effective_api_key", lambda settings: "")
    for tls in (False, True):
        report = cc.client_configs(_settings(tmp_path, tls))
        assert report["trust"] == {}
        assert not any("NODE_EXTRA_CA_CERTS" in client["text"] for client in report["clients"])
