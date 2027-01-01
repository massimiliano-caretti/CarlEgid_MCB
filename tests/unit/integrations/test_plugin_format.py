"""
Reading plugins and marketplaces of Claude Code's format (engine/storage/plugins/manifest.py): a valid plugin.json
with its custom component paths, malformed or missing manifests and bad names refused, paths that leave the folder
refused (in the manifest and in a marketplace entry), a symbolic link or a special file anywhere refusing the whole
plugin, the digest changing with any file, the hooks and MCP blocks merged from their files and the manifest, and a
marketplace's entries (relative folders, pluginRoot, github and url sources; an unusable one keeps its problem).
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from engine.storage.plugins import manifest
from engine.storage.plugins.manifest import PluginError


def write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def make_plugin(root: Path, name: str = "tools", *, hooks: dict | None = None, mcp: dict | None = None,
                extra: dict | None = None) -> Path:
    """A plugin folder with one command, one agent, one skill and optional hooks / MCP servers."""
    write(root / ".claude-plugin" / "plugin.json", json.dumps({"name": name, "version": "1.2.0",
                                                              "description": "Team tools",
                                                              "author": {"name": "Ada", "email": "ada@example.org"},
                                                              **(extra or {})}))
    write(root / "commands" / "review.md", "---\ndescription: Review the change\n---\nReview $ARGUMENTS carefully.\n")
    write(root / "agents" / "critic.md", "---\nname: critic\ndescription: A strict reviewer\n---\nBe strict.\n")
    write(root / "skills" / "notes" / "SKILL.md", "---\nname: notes\ndescription: Write release notes\n---\nList them.\n")
    if hooks is not None:
        write(root / "hooks" / "hooks.json", json.dumps({"hooks": hooks}))
    if mcp is not None:
        write(root / ".mcp.json", json.dumps({"mcpServers": mcp}))
    return root


# --------------------------------------------------------------------------- #
# plugin.json
# --------------------------------------------------------------------------- #

def test_a_valid_manifest_with_custom_component_paths(tmp_path):
    root = make_plugin(tmp_path / "p", extra={"commands": ["./extra/more.md"], "agents": "./team"})
    write(root / "extra" / "more.md", "More.\n")
    (root / "team").mkdir()
    data = manifest.read_manifest(root)
    assert (data["name"], data["version"], data["author"]) == ("tools", "1.2.0", "Ada ada@example.org")
    assert data["commands"] == ["extra/more.md"] and data["agents"] == ["team"]
    assert manifest.component_paths(root, data, "commands") == [root / "commands", root / "extra" / "more.md"]
    assert manifest.component_paths(root, data, "agents") == [root / "agents", root / "team"]


@pytest.mark.parametrize("text, problem", [
    (None, "is missing"),
    ("{not json", "not valid JSON"),
    ("[1, 2]", "not a JSON object"),
    (json.dumps({"name": "Bad Name"}), "lowercase"),
    (json.dumps({"version": "1"}), "lowercase"),
    (json.dumps({"name": "ok", "commands": 3}), "a path or a list of paths"),
])
def test_malformed_manifests_are_refused(tmp_path, text, problem):
    root = tmp_path / "p"
    root.mkdir()
    if text is not None:
        write(root / ".claude-plugin" / "plugin.json", text)
    with pytest.raises(PluginError, match=problem):
        manifest.read_manifest(root)


@pytest.mark.parametrize("path", ["../outside", "/etc", "a/../../b", "C:/x", "a\\b", ""])
def test_paths_leaving_the_plugin_are_refused(tmp_path, path):
    root = make_plugin(tmp_path / "p", extra={"commands": [path]})
    with pytest.raises(PluginError, match="leaves its folder"):
        manifest.read_manifest(root)


def test_a_symbolic_link_anywhere_refuses_the_plugin(tmp_path):
    root = make_plugin(tmp_path / "p")
    (tmp_path / "secret.txt").write_text("key", encoding="utf-8")
    os.symlink(tmp_path / "secret.txt", root / "commands" / "leak.md")
    with pytest.raises(PluginError, match="symbolic link"):
        manifest.walk(root)
    os.remove(root / "commands" / "leak.md")
    os.symlink(tmp_path, root / "skills" / "linked")                   # a linked folder too
    with pytest.raises(PluginError, match="symbolic link"):
        manifest.digest(root)


def test_a_special_file_and_an_oversized_tree_are_refused(tmp_path, monkeypatch):
    root = make_plugin(tmp_path / "p")
    os.mkfifo(root / "pipe")
    with pytest.raises(PluginError, match="special file"):
        manifest.walk(root)
    os.remove(root / "pipe")
    monkeypatch.setattr(manifest, "MAX_FILES", 2)
    with pytest.raises(PluginError, match="more than 2 files"):
        manifest.walk(root)


def test_the_digest_changes_with_any_file_and_ignores_the_git_folder(tmp_path):
    root = make_plugin(tmp_path / "p")
    first = manifest.digest(root)
    write(root / ".git" / "HEAD", "ref: refs/heads/main\n")
    assert manifest.digest(root) == first
    write(root / "commands" / "review.md", "---\ndescription: Review\n---\nSomething else.\n")
    assert manifest.digest(root) != first


def test_hooks_and_mcp_blocks_merge_files_and_the_manifest(tmp_path):
    hooks = {"PreToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", "command": "./guard.sh"}]}]}
    inline = {"Stop": [{"hooks": [{"type": "command", "command": "echo done"}]}]}
    root = make_plugin(tmp_path / "p", hooks=hooks, mcp={"db": {"command": "uvx", "args": ["db"]}},
                       extra={"hooks": inline, "mcpServers": {"api": {"type": "http", "url": "https://api.example.org/mcp"}}})
    data = manifest.read_manifest(root)
    assert set(manifest.hooks_block(root, data)) == {"PreToolUse", "Stop"}
    assert set(manifest.mcp_block(root, data)) == {"db", "api"}
    write(root / "hooks" / "hooks.json", "[]")
    with pytest.raises(PluginError):
        manifest.hooks_block(root, data)
    assert manifest.with_root("${CLAUDE_PLUGIN_ROOT}/x.sh", Path("/data/plugins/p")) == "/data/plugins/p/x.sh"


# --------------------------------------------------------------------------- #
# marketplace.json
# --------------------------------------------------------------------------- #

def test_marketplace_entries_and_their_sources(tmp_path):
    root = tmp_path / "market"
    write(root / ".claude-plugin" / "marketplace.json", json.dumps({
        "name": "team-market", "owner": {"name": "Team"}, "metadata": {"description": "Ours", "pluginRoot": "./plugins"},
        "plugins": [
            {"name": "local", "source": "./plugins/local", "description": "Here", "version": "1.0"},
            {"name": "rooted", "source": "rooted"},
            {"name": "hub", "source": {"source": "github", "repo": "owner/repo"}},
            {"name": "url", "source": {"source": "url", "url": "https://git.example.org/x.git"}},
            {"name": "escape", "source": "../../etc"},
            {"name": "Bad Name", "source": "./x"},
            {"name": "odd", "source": {"source": "npm", "package": "x"}},
            "not an object",
        ]}))
    market = manifest.read_marketplace(root)
    assert (market.name, market.description, market.owner) == ("team-market", "Ours", "Team")
    entries = {entry.name: entry for entry in market.plugins}
    assert entries["local"].path == "plugins/local" and entries["local"].version == "1.0"
    assert entries["rooted"].path == "plugins/rooted"                    # pluginRoot before a bare name
    assert entries["hub"].url == "https://github.com/owner/repo.git"
    assert entries["url"].url == "https://git.example.org/x.git"
    assert "leaves its folder" in entries["escape"].problem
    assert "lowercase" in entries["Bad Name"].problem and "Unsupported" in entries["odd"].problem
    assert len(market.plugins) == 7


def test_a_marketplace_without_a_plugin_list_is_refused(tmp_path):
    write(tmp_path / ".claude-plugin" / "marketplace.json", json.dumps({"name": "x"}))
    with pytest.raises(PluginError, match="plugins"):
        manifest.read_marketplace(tmp_path)
