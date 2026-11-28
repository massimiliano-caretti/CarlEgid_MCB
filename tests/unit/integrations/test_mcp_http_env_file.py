"""
A remote (HTTP) MCP connector reads its secrets from a credentials file too (2026-11-14, a known limitation: "env_file
only for stdio connectors"): a header value names ${VARIABLE}s of the connector's env / env_file, re-read at every
connection; a variable it does not have is a credentials error (never sent); the engine's environment is never read.
"""

from __future__ import annotations

import pytest

from engine.integrations import mcp_catalog
from engine.integrations.mcp_bridge import CredentialsFileError
from engine.integrations.mcp_http import headers_of


def test_a_header_is_filled_from_the_credentials_file_read_at_every_connection(tmp_path):
    file = tmp_path / "gh.env"
    file.write_text("export GITHUB_TOKEN='first'\n")
    config = {"url": "https://example.test/mcp", "env_file": str(file),
              "headers": {"Authorization": "Bearer ${GITHUB_TOKEN}", "X-Plain": "yes"}}
    assert headers_of(config) == {"Authorization": "Bearer first", "X-Plain": "yes"}
    file.write_text("GITHUB_TOKEN=rotated\n")
    assert headers_of(config)["Authorization"] == "Bearer rotated"           # a rotated token is picked up


def test_the_inline_env_works_and_the_engine_environment_is_never_read(monkeypatch):
    monkeypatch.setenv("CARLEGID_TELEGRAM_TOKEN", "engine-secret")
    assert headers_of({"env": {"KEY": "k1"}, "headers": {"X-Key": "${KEY}"}}) == {"X-Key": "k1"}
    with pytest.raises(CredentialsFileError):
        headers_of({"headers": {"X-Leak": "${CARLEGID_TELEGRAM_TOKEN}"}})


def test_a_filled_value_with_a_newline_is_never_sent(tmp_path):
    file = tmp_path / "bad.json"
    file.write_text('{"TOKEN": "a\\r\\nX-Injected: 1"}')
    assert headers_of({"env_file": str(file), "headers": {"Authorization": "Bearer ${TOKEN}"}}) == {}


def test_a_catalog_header_left_to_the_file_names_its_variable():
    entry = next(e for e in mcp_catalog.CATALOG if e.get("url") and e.get("headers")
                 and any(f.get("kind") == "secret" for f in e["fields"]))
    secret = next(f["key"] for f in entry["fields"] if f.get("kind") == "secret")
    values = {f["key"]: "https://example.test" if f["key"] == "url" else "x" for f in entry["fields"]
              if f.get("kind") != "secret"}
    config = mcp_catalog.build_config(entry["id"], values, secrets_from_file=True)
    assert any(f"${{{secret.upper()}}}" in value for value in config["headers"].values())
    typed = mcp_catalog.build_config(entry["id"], {**values, secret: "typed"}, secrets_from_file=True)
    assert not any("${" in value for value in typed["headers"].values())      # a typed secret is used as written
