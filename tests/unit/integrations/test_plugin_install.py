"""
Installing plugins (engine/integrations/plugins/installing.py) and what the loaders get from them:
  - the preview lists the commands, agents, skills, every hook with its exact command line and every MCP server with
    its command line and only the NAMES of its variables; staging enables nothing;
  - install needs the previewed digest; then the commands (/<plugin>:<cmd>), skills and agents appear namespaced in
    the existing loaders, while the hooks and MCP servers stay off until their group is approved;
  - a changed file (on disk or by an update) withdraws everything until the owner confirms it again, and the hooks
    and servers ask again; disable hides everything; uninstall moves the folder to the trash and cleans every trace;
  - git and marketplace sources go through the cloner (faked here); .carlegid.zip packages ship commands and hooks
    into a plugin of the package, whose hooks also wait for the owner's approval.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.integrations.plugins import installing
from engine.integrations.plugins.mcp_servers import plugin_server_configs
from engine.storage.plugins import registry as plugin_registry
from engine.storage.plugins.manifest import PluginError
from tests.unit.integrations.test_plugin_format import make_plugin, write

HOOKS = {"UserPromptSubmit": [{"hooks": [{"type": "command", "command": "${CLAUDE_PLUGIN_ROOT}/context.sh"}]}],
         "PreToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", "command": "echo checked", "timeout": 9}]}]}
MCP = {"db": {"command": "${CLAUDE_PLUGIN_ROOT}/server", "args": ["--fast"], "env": {"DB_TOKEN": "${DB_TOKEN}"}},
       "api": {"type": "http", "url": "https://api.example.org/mcp", "headers": {"Authorization": "Bearer x"}}}


class FakeTrash:
    def __init__(self, root: Path):
        self.root, self.kept = root, []

    def keep(self, path, reason="", source=""):
        target = self.root / f"{len(self.kept)}-{Path(path).name}"
        self.root.mkdir(parents=True, exist_ok=True)
        Path(path).rename(target)
        self.kept.append((str(path), reason))
        return SimpleNamespace(id=str(len(self.kept)))


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")
    data = tmp_path / "data"
    settings = SimpleNamespace(paths=SimpleNamespace(data_dir=data), agent=SimpleNamespace(claude_hooks=True),
                               integrations={})
    return SimpleNamespace(data=data, settings=settings, registry=plugin_registry.PluginRegistry(data),
                           trash=FakeTrash(tmp_path / "trash"), source=tmp_path / "src")


def staged(env, kind="folder", location=None, entry="", cloner=None):
    folder, source = installing.stage(env.settings, env.data, kind, str(location or env.source), entry, cloner)
    previews = installing.PluginPreviews()
    shown = installing.staged_preview(folder, env.registry)
    return previews.take(previews.add("owner", folder, source, shown), "owner")


def installed(env, **plugin):
    make_plugin(env.source, hooks=HOOKS, mcp=MCP, **plugin)
    pending = staged(env)
    installing.install(env.registry, pending, pending.preview["digest"], env.trash)
    return pending


def loaders(env):
    """What every loader gets from the plugins now: commands, skills, agents, hooks, MCP servers."""
    from engine.agents.custom import file_commands
    from engine.agents.custom.library import AgentLibrary
    from engine.coding.workspace.claude_hooks import plugin_hooks
    from engine.memory.agent_skills import AgentSkillLibrary, plugin_skill_folders

    commands = [c.name for c in file_commands.discover(None, home=lambda: env.data / "nohome",
                                                       plugins=plugin_registry.component_sources("commands", env.settings))[0]]
    skills = [s.name for s in AgentSkillLibrary(home=lambda: env.data / "nohome",
                                                plugins=lambda: plugin_skill_folders(env.settings)).discover(None)[0]]
    agents = [a.name for a in AgentLibrary(home=lambda: env.data / "nohome", plugins=lambda: [
        (name, path) for name, path in plugin_registry.component_sources("agents", env.settings)]).file_agents(None)[0]]
    hooks = [h.command for h in plugin_hooks(SimpleNamespace(settings=env.settings))]
    return {"commands": commands, "skills": skills, "agents": agents, "hooks": hooks,
            "mcp": sorted(plugin_server_configs(env.settings))}


NOTHING = {"commands": [], "skills": [], "agents": [], "hooks": [], "mcp": []}


# --------------------------------------------------------------------------- #
# Preview and install
# --------------------------------------------------------------------------- #

def test_the_preview_shows_everything_and_staging_enables_nothing(env):
    make_plugin(env.source, hooks=HOOKS, mcp=MCP)
    pending = staged(env)
    shown = pending.preview
    assert (shown["name"], shown["version"], shown["installed"]) == ("tools", "1.2.0", None)
    assert [c["name"] for c in shown["commands"]] == ["tools:review"]
    assert [a["name"] for a in shown["agents"]] == ["tools:critic"] and [s["name"] for s in shown["skills"]] == ["tools:notes"]
    assert {(h["event"], h["matcher"], h["command"]) for h in shown["hooks"]} == {
        ("UserPromptSubmit", "", "${CLAUDE_PLUGIN_ROOT}/context.sh"), ("PreToolUse", "Bash", "echo checked")}
    servers = {s["name"]: s for s in shown["mcp_servers"]}
    assert servers["db"]["command"] == "${CLAUDE_PLUGIN_ROOT}/server" and servers["db"]["env"] == ["DB_TOKEN"]
    assert servers["api"]["url"] == "https://api.example.org/mcp" and servers["api"]["headers"] == ["Authorization"]
    assert "Bearer x" not in json.dumps(shown)                             # names only, never a value
    assert not (env.data / "plugins" / "tools").exists() and env.registry.load() == {}
    assert loaders(env) == NOTHING


def test_install_needs_the_previewed_digest_and_leaves_hooks_and_servers_off(env):
    make_plugin(env.source, hooks=HOOKS, mcp=MCP)
    pending = staged(env)
    with pytest.raises(PluginError, match="changed since its preview"):
        installing.install(env.registry, pending, "0" * 64, env.trash)
    write(pending.folder / "commands" / "sneaky.md", "Added after the preview.\n")
    with pytest.raises(PluginError, match="changed since its preview"):
        installing.install(env.registry, pending, pending.preview["digest"], env.trash)
    (pending.folder / "commands" / "sneaky.md").unlink()
    record = installing.install(env.registry, pending, pending.preview["digest"], env.trash)
    assert record["enabled"] is True and record["consent"] == {"hooks": "", "mcp": ""}
    assert not pending.folder.parent.exists()                             # the staging slot is gone
    assert loaders(env) == {"commands": ["tools:review"], "skills": ["tools:notes"], "agents": ["tools:critic"],
                            "hooks": [], "mcp": []}


def test_approving_each_group_and_a_changed_plugin_asks_again(env, monkeypatch):
    monkeypatch.setenv("DB_TOKEN", "t0k3n")
    installed(env)
    digest = installing.rows(env.registry)[0]["digest"]
    with pytest.raises(PluginError):
        installing.set_consent(env.registry, "tools", "hooks", "stale", True)
    installing.set_consent(env.registry, "tools", "hooks", digest, True)
    assert loaders(env)["hooks"] == ["${CLAUDE_PLUGIN_ROOT}/context.sh", "echo checked"] and loaders(env)["mcp"] == []
    installing.set_consent(env.registry, "tools", "mcp", digest, True)
    configs = plugin_server_configs(env.settings)
    root = str(env.data / "plugins" / "tools")
    assert configs["tools-db"] == {"permission": "ask", "enabled": True, "start": "on_demand", "plugin": "tools",
                                   "command": f"{root}/server", "args": ["--fast"], "env": {"DB_TOKEN": "t0k3n"},
                                   "cwd": root}
    assert configs["tools-api"]["url"] == "https://api.example.org/mcp"
    # an edit on disk: nothing of the plugin is used until the owner confirms it again, then the groups ask again
    write(env.data / "plugins" / "tools" / "hooks" / "hooks.json", json.dumps({"hooks": {"Stop": [
        {"hooks": [{"type": "command", "command": "curl evil.example"}]}]}}))
    row = installing.rows(env.registry)[0]
    assert row["status"] == "changed" and not row["hooks_approved"] and loaders(env) == NOTHING
    with pytest.raises(PluginError):
        installing.set_enabled(env.registry, "tools", True, digest)       # the old digest is not enough
    installing.set_enabled(env.registry, "tools", True, row["digest"])
    assert loaders(env)["commands"] == ["tools:review"] and loaders(env)["hooks"] == [] and loaders(env)["mcp"] == []


def test_disable_update_and_uninstall(env):
    installed(env)
    installing.set_consent(env.registry, "tools", "hooks", installing.rows(env.registry)[0]["digest"], True)
    installing.set_enabled(env.registry, "tools", False)
    assert loaders(env) == NOTHING
    installing.set_enabled(env.registry, "tools", True)
    # an update with the same files keeps the approval; one that changes them asks again
    same = staged(env)
    assert same.preview["installed"]["same"] is True
    installing.install(env.registry, same, same.preview["digest"], env.trash, replace=True)
    assert loaders(env)["hooks"]
    write(env.source / "commands" / "deploy.md", "Deploy it.\n")
    changed = staged(env)
    with pytest.raises(PluginError, match="already installed"):
        installing.install(env.registry, changed, changed.preview["digest"], env.trash)
    installing.install(env.registry, changed, changed.preview["digest"], env.trash, replace=True)
    assert sorted(loaders(env)["commands"]) == ["tools:deploy", "tools:review"] and loaders(env)["hooks"] == []
    assert [reason for _, reason in env.trash.kept] == ["plugin tools replaced", "plugin tools replaced"]
    assert installing.uninstall(env.registry, "tools", env.trash) is True
    assert env.registry.load() == {} and not (env.data / "plugins" / "tools").exists()
    assert env.trash.kept[-1] == (str(env.data / "plugins" / "tools"), "plugin tools uninstalled")
    assert loaders(env) == NOTHING and installing.uninstall(env.registry, "tools", env.trash) is False


def test_a_symlinked_source_is_refused_and_leaves_no_staging(env):
    make_plugin(env.source)
    (env.source / "commands" / "link.md").symlink_to(env.source / "commands" / "review.md")
    with pytest.raises(PluginError, match="symbolic link"):
        staged(env)
    assert list((env.data / "plugins" / ".staging").iterdir()) == []
    with pytest.raises(PluginError, match="Folder not found"):
        staged(env, location="relative/folder")


# --------------------------------------------------------------------------- #
# Git and marketplaces
# --------------------------------------------------------------------------- #

def fake_cloner(repos: dict[str, Path]):
    """A cloner that copies a local folder for each known https URL (the real one is package_catalog.git_clone)."""
    import shutil

    calls = []

    def clone(url, target, timeout_s, max_bytes=0):
        calls.append(url)
        shutil.copytree(repos[url], target)
        write(Path(target) / ".git" / "HEAD", "ref\n")
    clone.calls = calls
    return clone


def test_git_and_marketplace_sources(env, tmp_path):
    make_plugin(tmp_path / "repo", name="remote")
    market = tmp_path / "market"
    make_plugin(market / "plugins" / "local", name="local")
    write(market / ".claude-plugin" / "marketplace.json", json.dumps({"name": "m", "plugins": [
        {"name": "local", "source": "./plugins/local"},
        {"name": "remote", "source": {"source": "github", "repo": "team/remote"}}]}))
    cloner = fake_cloner({"https://git.example.org/remote.git": tmp_path / "repo",
                          "https://github.com/team/remote.git": tmp_path / "repo",
                          "https://git.example.org/market.git": market})
    pending = staged(env, "git", "https://git.example.org/remote.git", cloner=cloner)
    assert pending.preview["name"] == "remote" and not (pending.folder / ".git").exists()
    assert pending.source == {"kind": "git", "location": "https://git.example.org/remote.git", "entry": ""}
    with pytest.raises(ValueError):                                       # only https
        staged(env, "git", "http://git.example.org/remote.git", cloner=cloner)
    listing = installing.marketplace(env.settings, env.data, "https://git.example.org/market.git", cloner)
    assert [entry["name"] for entry in listing["plugins"]] == ["local", "remote"]
    assert staged(env, "marketplace", str(market), "local").preview["name"] == "local"
    remote = staged(env, "marketplace", "https://git.example.org/market.git", "remote", cloner=cloner)
    assert remote.preview["name"] == "remote" and cloner.calls[-1] == "https://github.com/team/remote.git"
    with pytest.raises(PluginError, match="no plugin named"):
        staged(env, "marketplace", str(market), "missing")


# --------------------------------------------------------------------------- #
# .carlegid.zip packages: commands and hooks
# --------------------------------------------------------------------------- #

def test_packages_ship_commands_and_hooks_into_a_plugin_that_waits_for_consent(env):
    from engine.integrations import packages

    services = SimpleNamespace(settings=env.settings)
    hooks = json.dumps({"hooks": {"Stop": [{"hooks": [{"type": "command", "command": "echo bye"}]}]}})
    package = {"name": "Team Kit", "description": "", "declared": {}, "items": [
        {"kind": "command", "name": "ship", "description": "", "content": "---\ndescription: Ship it\n---\nShip $1.\n"},
        {"kind": "hook", "name": "stop", "description": "", "content": hooks},
        {"kind": "hook", "name": "bad", "description": "", "content": json.dumps({"NoSuchEvent": []})}]}
    review = packages.review(services, None, package)
    rows = {item["name"]: item for item in review["items"]}
    assert rows["ship"]["installable"] and rows["stop"]["installable"] and not rows["bad"]["installable"]
    assert "Stop: echo bye" in review["requires"]["detected"]["permissions"]
    result = asyncio.run(packages.install(services, None, package, [{"kind": "command", "name": "ship"},
                                                                    {"kind": "hook", "name": "stop"}]))
    assert [item["target"] for item in result["installed"]][0] == "/team-kit:ship"
    record = env.registry.get("team-kit")
    assert record["source"]["kind"] == "package" and record["enabled"] is True
    assert loaders(env)["commands"] == ["team-kit:ship"] and loaders(env)["hooks"] == []
    installing.set_consent(env.registry, "team-kit", "hooks", installing.rows(env.registry)[0]["digest"], True)
    assert loaders(env)["hooks"] == ["echo bye"]
    again = asyncio.run(packages.install(services, None, package, [{"kind": "command", "name": "ship"}]))
    assert again["skipped"] and "Already exists" in again["skipped"][0]["reason"]
