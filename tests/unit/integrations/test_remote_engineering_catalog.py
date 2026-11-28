"""
I34 engineering services in the MCP catalog (engine/integrations/mcp_catalog.py), signed in through the OAuth flow of
engine/integrations/mcp_oauth.py:

  - Linear (read-only address + the documented `read` scope), Sentry, Atlassian (Rovo MCP: Jira, Confluence): fixed
    https addresses of the vendors' official remote servers (checked against their documentation 2026-10-09), OAuth,
    the disclosure fields with a risk note that says how to keep them read-only;
  - the configuration: the fixed address (nothing typed can change it), the entry's scope (never typed), the optional
    client id / secret masked;
  - the sign-in requests only the entry's scope instead of every scope the server lists; without one, as before.
"""

import asyncio

import pytest

from engine.integrations.mcp_catalog import CATALOG, build_config, catalog, catalog_entry, masked
from engine.security.guards.url_guard import static_problem
from tests.unit.integrations.test_mcp_oauth import MCP, FakeServers, manager_for, sign_in

EXPECTED = {
    "linear": "https://mcp.linear.app/mcp/readonly",
    "sentry": "https://mcp.sentry.dev/mcp",
    "atlassian": "https://mcp.atlassian.com/v2/mcp",
}


@pytest.mark.parametrize("entry_id, url", EXPECTED.items())
def test_entries_are_fixed_official_https_oauth_addresses(entry_id, url):
    entry = catalog_entry(entry_id)
    assert entry is not None and entry["url"] == url and entry["oauth"] is True
    assert url.startswith("https://") and "{" not in url and static_problem(url) is None
    assert entry["network"] == "internet" and entry["files"] == "none" and url in entry["source"]
    assert not [field for field in entry["fields"] if not field.get("optional")]      # nothing to type
    listed = next(item for item in catalog() if item["id"] == entry_id)
    assert listed["oauth"] is True and listed["available"] is True                   # no program needed


def test_linear_is_read_only_and_the_others_say_how_to_stay_read_only():
    linear = catalog_entry("linear")
    assert linear["url"].endswith("/readonly") and linear["oauth_scope"] == "read" and linear["risk"] == "medium"
    for entry_id in ("sentry", "atlassian"):
        entry = catalog_entry(entry_id)
        assert entry["risk"] == "high" and "Ask before every use" in entry["risk_note"]
    assert "read_jira" in catalog_entry("atlassian")["risk_note"]


def test_configuration_cannot_be_redirected_or_widened():
    config = build_config("linear", {"url": "https://evil.example.com/mcp", "scope": "write admin"})
    assert config == {"template": "linear", "permission": "ask", "enabled": True,
                      "url": "https://mcp.linear.app/mcp/readonly", "oauth": {"scope": "read"}}
    sentry = build_config("sentry", {"client_id": "app", "client_secret": "s3cr3t"})
    assert sentry["url"] == EXPECTED["sentry"] and sentry["oauth"] == {"client_id": "app", "client_secret": "s3cr3t"}
    assert masked(sentry)["oauth"]["client_secret"] == "********"
    assert build_config("atlassian", {})["oauth"] == {}


def test_catalog_still_has_the_generic_oauth_entry_unchanged():
    assert build_config("remote-oauth", {"url": "https://mcp.example.com/mcp"})["oauth"] == {}
    ids = [entry["id"] for entry in CATALOG]
    assert len(ids) == len(set(ids))


def test_sign_in_requests_only_the_entry_scope(tmp_path):
    servers = FakeServers(resource={"scopes_supported": ["read", "write", "admin"]})
    _, query = asyncio.run(sign_in(manager_for(servers, tmp_path), servers,
                                   config={"url": MCP, "oauth": {"scope": "read"}}))
    assert query["scope"] == ["read"]
    servers = FakeServers(resource={"scopes_supported": ["read", "write", "admin"]})
    _, query = asyncio.run(sign_in(manager_for(servers, tmp_path / "b"), servers, config={"url": MCP, "oauth": {}}))
    assert query["scope"] == ["read write admin"]                                     # without one: as before
