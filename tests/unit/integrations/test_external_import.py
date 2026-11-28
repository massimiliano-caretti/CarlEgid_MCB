"""
The import from Claude Code / Cursor (engine/integrations/external_import) on a fake home folder:

  - the preview reads ~/.claude/settings.json (permissions, hooks), ~/.claude.json and ~/.cursor/mcp.json
    (mcpServers), ~/.claude/agents|commands|skills, ~/.claude/CLAUDE.md, Cursor's rules;
    malformed files and entries are left out with a problem named; NOTHING is written by it;
  - each group is written only when confirmed with the digest of the preview, exactly as previewed: the permission
    rules into settings.local.yaml (never settings.yaml), the MCP servers disabled with ${VAR} kept, the Cursor
    rules appended to the permanent instructions; a file changed after the preview refuses the write;
  - an imported connector is expanded from the environment only once enabled.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml

from engine.integrations.external_import import mcp_servers
from engine.integrations.external_import.local_settings import local_settings_path
from engine.integrations.external_import.preview import ImportRefused, apply_group, build_preview


def write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def fake_home(home: Path) -> Path:
    write(home / ".claude" / "settings.json", json.dumps({
        "permissions": {"allow": ["Bash(npm test:*)", "Read(src/**)", 42], "deny": ["Bash(rm -rf:*)"], "ask": "x"},
        "hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", "command": "./guard.sh"}]}]}}))
    write(home / ".claude.json", json.dumps({"numStartups": 3, "projects": {"/x": {}}, "mcpServers": {
        "GitHub": {"command": "npx", "args": ["-y", "gh-mcp"], "env": {"GITHUB_TOKEN": "${GH_TOKEN}"}},
        "broken": {"type": "ws"}}}))
    write(home / ".cursor" / "mcp.json", json.dumps({"mcpServers": {
        "docs": {"url": "https://docs.example.com/mcp", "headers": {"X-Key": "${DOCS_KEY}"}},
        "github": {"command": "other"}}}))
    write(home / ".claude" / "agents" / "reviewer.md", "---\nname: reviewer\n---\nReview.")
    write(home / ".claude" / "commands" / "git" / "ship.md", "Ship it.")
    write(home / ".claude" / "skills" / "pdf" / "SKILL.md", "---\nname: pdf\n---\n")
    write(home / ".claude" / "CLAUDE.md", "Be brief.")
    write(home / ".cursor" / "rules" / "style.mdc", "---\ndescription: style\n---\nUse tabs in Go files.")
    write(home / ".claude" / "projects" / "-home-x" / "a1.jsonl", "{}\n")
    return home


@pytest.fixture()
def home(tmp_path, monkeypatch):
    monkeypatch.delenv("CARLEGID_LOCAL_CONFIG", raising=False)
    return fake_home(tmp_path / "home")


def groups_of(preview):
    return {group["id"]: group for group in preview["groups"]}


def test_the_preview_reads_everything_and_writes_nothing(services, home):
    instructions = services.user_instructions.read()
    preview = build_preview(services, home)
    groups = groups_of(preview)
    assert [item["label"] for item in groups["permissions"]["items"]] == [
        "allow: Bash(npm test:*)", "allow: Read(src/**)", "deny: Bash(rm -rf:*)"]
    assert groups["permissions"]["action"] == "apply" and groups["permissions"]["new"] == 3
    assert groups["permissions"]["target"].endswith("settings.local.yaml")
    assert [item["label"] for item in groups["mcp"]["items"]] == ["github", "docs"]
    assert "GH_TOKEN" in groups["mcp"]["items"][0]["detail"] and "(~/.claude.json)" in groups["mcp"]["items"][0]["detail"]
    assert groups["instructions"]["items"][0]["detail"] == "Use tabs in Go files."
    assert groups["hooks"]["action"] == "shown" and groups["hooks"]["items"][0]["detail"] == "./guard.sh"
    assert groups["hooks"]["items"][0]["label"].startswith("before_tool (run_shell")
    assert {item["label"] for item in groups["listed"]["items"]} == {
        "agent: reviewer", "command: git/ship", "skill: pdf", "instructions: CLAUDE.md"}
    problems = " ".join(preview["problems"])
    assert "42" in problems and '"ask" is not a list' in problems and '"ws"' in problems
    assert "already listed by another file" in problems
    assert preview["not_done"] == []                         # the chat history has its own preview (history.py)
    # nothing written
    assert not local_settings_path().exists() and services.mcp_config.load() == {}
    assert services.user_instructions.read() == instructions


def test_each_group_is_written_only_when_confirmed_exactly_as_previewed(services, home):
    preview = groups_of(build_preview(services, home))
    with pytest.raises(ImportRefused):
        apply_group(services, "permissions", "wrong digest", home)
    with pytest.raises(ImportRefused):
        apply_group(services, "hooks", "", home)                             # a shown group is never written
    assert not local_settings_path().exists()
    done = apply_group(services, "permissions", preview["permissions"]["digest"], home)
    assert done["written"] == ["allow: Bash(npm test:*)", "allow: Read(src/**)", "deny: Bash(rm -rf:*)"]
    local = yaml.safe_load(local_settings_path().read_text())
    assert local["agent"]["permission_rules"] == {"allow": ["Bash(npm test:*)", "Read(src/**)"],
                                                  "deny": ["Bash(rm -rf:*)"], "ask": []}
    assert services.settings.agent.permission_rules == local["agent"]["permission_rules"]
    assert services.mcp_config.load() == {}                                  # the other groups untouched
    again = groups_of(build_preview(services, home))
    assert again["permissions"]["action"] == "shown" and {i["state"] for i in again["permissions"]["items"]} == {"present"}

    write(home / ".cursor" / "mcp.json", json.dumps({"mcpServers": {"docs": {"url": "https://changed.example/mcp"}}}))
    with pytest.raises(ImportRefused):
        apply_group(services, "mcp", preview["mcp"]["digest"], home)         # changed since the preview
    fresh = groups_of(build_preview(services, home))
    assert apply_group(services, "mcp", fresh["mcp"]["digest"], home)["written"] == ["github", "docs"]
    stored = services.mcp_config.load()
    assert stored["github"]["enabled"] is False and stored["github"]["env"] == {"GITHUB_TOKEN": "${GH_TOKEN}"}
    assert stored["docs"]["permission"] == "ask" and stored["docs"]["imported_from"] == "~/.cursor/mcp.json"
    assert all(item["enable"] for item in groups_of(build_preview(services, home))["mcp"]["items"])

    rules = groups_of(build_preview(services, home))["instructions"]
    apply_group(services, "instructions", rules["digest"], home)
    text = services.user_instructions.read()
    assert "### From Cursor rules (~/.cursor/rules/style.mdc)\nUse tabs in Go files." in text
    assert groups_of(build_preview(services, home))["instructions"]["action"] == "shown"


def test_an_imported_connector_is_expanded_only_once_enabled(services, home, monkeypatch):
    monkeypatch.setenv("GH_TOKEN", "tok-1")
    preview = groups_of(build_preview(services, home))
    apply_group(services, "mcp", preview["mcp"]["digest"], home)
    from engine.integrations.mcp_project import connector_configs

    assert connector_configs(services)["github"]["env"] == {"GITHUB_TOKEN": "${GH_TOKEN}"}
    assert mcp_servers.enable_imported(services.mcp_config, "github") is True
    assert mcp_servers.enable_imported(services.mcp_config, "github") is False       # already enabled
    assert mcp_servers.enable_imported(services.mcp_config, "missing") is False
    assert connector_configs(services)["github"]["env"] == {"GITHUB_TOKEN": "tok-1"}
    assert services.mcp_config.load()["github"]["env"] == {"GITHUB_TOKEN": "${GH_TOKEN}"}  # the store keeps ${VAR}


def test_an_empty_or_malformed_home_gives_an_empty_preview_with_problems(services, tmp_path):
    empty = build_preview(services, tmp_path / "nobody")
    assert all(group["items"] == [] and group["action"] == "shown" for group in empty["groups"])
    assert empty["problems"] == [] and empty["not_done"] == []
    bad = tmp_path / "bad"
    write(bad / ".claude" / "settings.json", "[1, 2]")
    write(bad / ".claude.json", "{broken")
    write(bad / ".cursor" / "mcp.json", json.dumps({"mcpServers": ["not", "an", "object"]}))
    problems = " ".join(build_preview(services, bad)["problems"])
    assert "top level is not an object" in problems and "not valid JSON" in problems
    assert '"mcpServers" is not an object' in problems
