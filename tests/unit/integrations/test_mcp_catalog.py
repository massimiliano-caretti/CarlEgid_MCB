"""
I20: the MCP catalog extended. Every entry declares what it can do (permissions, network, files, risk and a note,
source) so the interface shows it before enabling; the new entries build valid configurations; the old ones are
unchanged.
"""

import re

import pytest

from engine.integrations.mcp_catalog import (CATALOG, DISCLOSURE_KEYS, FILE_LEVELS, NETWORK_LEVELS, RISK_LEVELS,
                                             build_config, catalog, masked, package_spec)

ORIGINAL_IDS = {"filesystem", "github", "git", "sqlite", "postgres", "notion", "brave-search", "slack", "remote"}


def test_every_entry_has_the_disclosure_fields():
    for entry in CATALOG:
        for key in DISCLOSURE_KEYS:
            assert entry.get(key), (entry["id"], key)
        assert isinstance(entry["permissions"], list) and all(isinstance(p, str) and p for p in entry["permissions"])
        assert entry["network"] in NETWORK_LEVELS, entry["id"]
        assert entry["files"] in FILE_LEVELS, entry["id"]
        assert entry["risk"] in RISK_LEVELS, entry["id"]
        assert len(entry["risk_note"]) > 15, entry["id"]


def test_entries_are_well_formed_and_unique():
    ids = [entry["id"] for entry in CATALOG]
    assert len(ids) == len(set(ids))
    assert ORIGINAL_IDS <= set(ids) and len(ids) > len(ORIGINAL_IDS)
    for entry in CATALOG:
        assert bool(entry.get("command")) != bool(entry.get("url")), entry["id"]
        placeholders = set(re.findall(r"\{(\w+)\}", " ".join([*(entry.get("args") or []), *(entry.get("env") or {}).values(),
                                                              entry.get("url", "")])))
        keys = {field["key"] for field in entry["fields"]}
        assert placeholders <= keys, entry["id"]                # every placeholder has a field
        for field in entry["fields"]:
            assert field["kind"] in ("path", "secret", "text"), entry["id"]


def test_packages_are_known_official_or_vendor_ones():
    """Only packages checked to exist: npx entries name an npm package, uvx entries a PyPI one."""
    for entry in CATALOG:
        if entry.get("command") == "npx":
            package, _ = package_spec(entry)
            assert re.fullmatch(r"(@[a-z0-9-]+/)?[a-z0-9.-]+", package), package
            assert entry["source"].startswith("npm "), entry["id"]
            assert entry["source"].split()[1] == package, entry["id"]
        elif entry.get("command") == "uvx":
            assert entry["source"].startswith("PyPI "), entry["id"]
            assert package_spec(entry)[0] == entry["source"].split()[1]


def test_every_package_is_pinned_to_an_exact_version():
    """AR-29: a first start runs the release checked when the entry was written, never whatever is current."""
    packaged = [entry for entry in CATALOG if entry.get("command") in ("npx", "uvx")]
    assert len(packaged) == 20                    # + blender, freecad (OWN-4)
    for entry in packaged:
        package, version = package_spec(entry)
        assert re.fullmatch(r"\d+(\.\d+)+", version), (entry["id"], version)        # no @latest, no range, no tag
        assert not any("latest" in arg for arg in entry["args"]), entry["id"]
    assert package_spec({"command": "npx", "args": ["-y", "@playwright/mcp"]}) == ("@playwright/mcp", "")
    assert package_spec({"command": "npx", "args": ["-y", "pkg@latest"]}) == ("pkg", "latest")
    assert package_spec({"url": "https://x"}) == ("", "")


def test_catalog_route_payload_carries_the_disclosure():
    for item in catalog():
        for key in (*DISCLOSURE_KEYS, "id", "name", "description", "fields", "available", "oauth", "version"):
            assert key in item, (item["id"], key)
    shown = {item["id"]: item["version"] for item in catalog()}
    assert shown["playwright"] == "0.0.83" and shown["git"] == "2026.10.10" and shown["remote"] == ""


@pytest.mark.parametrize("entry", [e for e in CATALOG if e["id"] not in ORIGINAL_IDS], ids=lambda e: e["id"])
def test_new_entries_build_a_configuration(entry):
    values = {field["key"]: ("https://mcp.example.com/mcp" if field["key"] == "url" else "/tmp/x")
              for field in entry["fields"] if not field.get("optional")}
    config = build_config(entry["id"], values)
    assert config["permission"] == "ask" and config["enabled"] is True
    assert config.get("command") or config.get("url")
    filled = [*(config.get("args") or []), *(config.get("env") or {}).values(), config.get("url", "")]
    assert not any("{" in value for value in filled)


def test_original_entries_build_the_same_configuration_as_before():
    assert build_config("filesystem", {"folder": "/home/u/docs"}) == {
        "template": "filesystem", "permission": "ask", "enabled": True, "command": "npx",
        "args": ["-y", "@modelcontextprotocol/server-filesystem@1.0.0", "/home/u/docs"]}
    assert build_config("remote", {"url": "http://127.0.0.1:8000/mcp"}, "auto") == {
        "template": "remote", "permission": "auto", "enabled": True, "url": "http://127.0.0.1:8000/mcp"}
    assert masked(build_config("github", {"token": "ghp_x"}))["env"] == {"GITHUB_PERSONAL_ACCESS_TOKEN": "********"}


def test_oauth_entry_keeps_the_client_secret_masked():
    config = build_config("remote-oauth", {"url": "https://mcp.example.com/mcp", "client_id": "app", "client_secret": "s3cr3t"})
    assert config["oauth"] == {"client_id": "app", "client_secret": "s3cr3t"}
    assert masked(config)["oauth"] == {"client_id": "app", "client_secret": "********"}
    assert build_config("remote-oauth", {"url": "https://mcp.example.com/mcp"})["oauth"] == {}
