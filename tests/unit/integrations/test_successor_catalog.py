"""
CN-8 (+ CN-5 Hugging Face): the official successors of the five archived reference packages of the MCP catalogue
(engine/integrations/mcp_catalog.py) and the vendors' own remote servers.

  - every archived entry names its successor ("replaced_by": an entry id or "builtin:<tool>") and still builds the
    configuration it always built (connectors already configured with it keep working);
  - GitHub's read-only address and header are fixed, the token goes only into the Authorization header (masked);
  - GitLab's address is built from the typed instance address (a trailing "/" too), with the documented `mcp` scope;
  - Slack needs the owner's own app (client id and secret are required: no dynamic registration);
  - the PostgreSQL successor runs in restricted (read-only) mode, the connection address masked;
  - a package export keeps the GitLab address and never the GitHub token.
"""

import json
from types import SimpleNamespace

import pytest

from engine.integrations.mcp_catalog import CATALOG, build_config, catalog, catalog_entry, masked
from engine.integrations.packages.handlers import HANDLERS

ARCHIVED = {"github": "github-remote", "sqlite": "builtin:query_sqlite", "postgres": "postgres-pro",
            "brave-search": "brave", "slack": "slack-remote"}


def test_every_archived_entry_names_an_existing_successor():
    ids = {entry["id"] for entry in CATALOG}
    for entry_id, successor in ARCHIVED.items():
        entry = catalog_entry(entry_id)
        assert "(archived)" in entry["source"] and entry["replaced_by"] == successor
        assert successor.startswith("builtin:") or successor in ids
    listed = {item["id"]: item["replaced_by"] for item in catalog()}
    assert listed["github"] == "github-remote" and listed["github-remote"] == ""
    archived = [entry["id"] for entry in CATALOG if "(archived)" in entry["source"]]
    assert sorted(archived) == sorted(ARCHIVED)                     # a new archived entry needs its successor


def test_builtin_successor_is_a_registered_tool():
    from engine.tools.framework.registry import default_tools

    names = {tool.name for tool in default_tools()}
    assert ARCHIVED["sqlite"].split(":", 1)[1] in names and "edit_sqlite" in names


def test_github_remote_is_read_only_and_keeps_the_token_in_a_masked_header():
    config = build_config("github-remote", {"token": "github_pat_secret", "url": "https://evil.example.com"})
    assert config["url"] == "https://api.githubcopilot.com/mcp/readonly"
    assert config["headers"] == {"Authorization": "Bearer github_pat_secret", "X-MCP-Readonly": "true"}
    shown = masked(config)
    assert "github_pat_secret" not in json.dumps(shown) and shown["headers"]["Authorization"] == "********"
    assert "oauth" not in config


@pytest.mark.parametrize("typed", ["https://gitlab.example.org", "https://gitlab.example.org/ "])
def test_gitlab_address_comes_from_the_instance(typed):
    config = build_config("gitlab", {"url": typed})
    assert config["url"] == "https://gitlab.example.org/api/v4/mcp" and config["oauth"] == {"scope": "mcp"}


def test_gitlab_refuses_a_non_http_instance():
    with pytest.raises(ValueError):
        build_config("gitlab", {"url": "file:///etc"})


def test_slack_needs_the_owners_app():
    with pytest.raises(ValueError):
        build_config("slack-remote", {})
    config = build_config("slack-remote", {"client_id": "123.456", "client_secret": "s3cr3t"})
    assert config["url"] == "https://mcp.slack.com/mcp" and masked(config)["oauth"]["client_secret"] == "********"


def test_postgres_successor_is_restricted_and_masked():
    config = build_config("postgres-pro", {"url": "postgresql://reader:pw@db/app"})
    assert config["args"] == ["postgres-mcp@0.3.0", "--access-mode=restricted"]
    assert masked(config)["env"] == {"DATABASE_URI": "********"}


def test_remote_vendor_entries_are_fixed_https_addresses():
    for entry_id in ("notion-remote", "slack-remote", "huggingface", "github-remote"):
        entry = catalog_entry(entry_id)
        assert entry["url"].startswith("https://") and "{" not in entry["url"] and entry["url"] in entry["source"]


class _Store:
    def __init__(self, servers):
        self._servers = servers

    def load(self):
        return self._servers


def test_export_keeps_the_instance_address_and_drops_the_token():
    servers = {"gl": build_config("gitlab", {"url": "https://gitlab.example.org"}),
               "gh": build_config("github-remote", {"token": "github_pat_secret"})}
    services = SimpleNamespace(mcp_config=_Store(servers))
    handler = HANDLERS["mcp"]
    gitlab, _ = handler.export(services, None, "gl")
    assert json.loads(gitlab)["values"] == {"url": "https://gitlab.example.org"}
    github, _ = handler.export(services, None, "gh")
    assert "github_pat_secret" not in github and json.loads(github)["secrets_needed"] == ["token"]
