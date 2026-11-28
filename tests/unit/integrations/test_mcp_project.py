"""
A project's own MCP servers (engine/integrations/mcp_project_file.py, mcp_project.py):

  - .mcp.json in Claude Code's format (stdio, http, sse, Cursor's bare url) becomes connector configurations; a
    malformed entry or file is left out with a problem named, the rest is still read;
  - consent: the first owner turn asks ONE always-asked dialog listing the servers and the variable names they read;
    the answer is stored with the file's sha256; a denied list is not asked again, a changed file is; a dismissed
    dialog stores nothing; network users, chats without computer access and unattended turns are never asked;
  - nothing starts before the approval (the real fake MCP server of the bridge tests); after it the connector runs
    on demand in the project folder, every call asks, ${VAR} comes from the engine's environment only now; its
    tools are out of other projects' turns and refused there; a changed file refuses the calls and removes them.
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.integrations import mcp_project
from engine.integrations.mcp_catalog import McpConfigStore
from engine.integrations.mcp_project_file import (describe_server, expand_config, read_project_servers,
                                                  read_server_file, variables_of)

FAKE = Path(__file__).resolve().parents[2] / "support" / "fake_mcp_server.py"


def write_mcp(root: Path, servers: dict) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    path = root / ".mcp.json"
    path.write_text(json.dumps({"mcpServers": servers}), encoding="utf-8")
    return path


class Permissions:
    """The permission manager's request(): records each dialog, answers as told."""

    def __init__(self, answer=True, answered=True):
        self.answer, self.answered, self.asked = answer, answered, []

    async def request(self, conversation_id, tool, arguments, summary, emit, force_ask=False, always_ask=False,
                      report=None, warning=""):
        self.asked.append({"tool": tool, "summary": summary, "force": force_ask, "always": always_ask})
        if report is not None:
            report["answered"] = self.answered
        return self.answer

    def set_policy(self, name, policy):
        pass


def make_services(tmp_path, permissions=None, bridge=None):
    settings = SimpleNamespace(paths=SimpleNamespace(data_dir=tmp_path / "data"),
                               agent=SimpleNamespace(project_mcp=True, max_tool_output_chars=4000), mcp_servers={})
    from engine.tools.framework.registry import ToolRegistry
    return SimpleNamespace(settings=settings, mcp_config=McpConfigStore(tmp_path / "data" / "mcp_servers.json"),
                           permissions=permissions or Permissions(), mcp=bridge, tools=ToolRegistry([]))


def context(**extra):
    async def emit(event):
        pass
    values = {"conversation_id": "c1", "emit": emit, "restricted": False, "computer_access": True,
              "interactive": True, **extra}
    return SimpleNamespace(**values)


# --------------------------------------------------------------------------- #
# The file format
# --------------------------------------------------------------------------- #

def test_the_claude_code_and_cursor_shapes_and_the_malformed_entries(tmp_path):
    write_mcp(tmp_path, {
        "files": {"command": "npx", "args": ["-y", "server-files", "."], "env": {"TOKEN": "${FILES_TOKEN}"}},
        "remote": {"type": "http", "url": "https://mcp.example.com/mcp", "headers": {"Authorization": "Bearer ${KEY}"}},
        "legacy": {"type": "sse", "url": "http://localhost:9000/sse"},
        "cursor": {"url": "https://cursor.example.com/mcp"},
        "broken": {"command": ["not", "a", "text"]},
        "nothing": {"args": []},
        "socket": {"type": "ws", "url": "ws://x"},
        "badargs": {"command": "x", "args": "not a list"},
    })
    found = read_project_servers(tmp_path)
    assert found.servers == {
        "files": {"command": "npx", "args": ["-y", "server-files", "."], "env": {"TOKEN": "${FILES_TOKEN}"}},
        "remote": {"url": "https://mcp.example.com/mcp", "transport": "streamable-http",
                   "headers": {"Authorization": "Bearer ${KEY}"}},
        "legacy": {"url": "http://localhost:9000/sse", "transport": "sse", "headers": {}},
        "cursor": {"url": "https://cursor.example.com/mcp", "transport": "streamable-http", "headers": {}},
    }
    assert len(found.problems) == 4 and any("broken" in p for p in found.problems)
    assert any('"ws"' in p for p in found.problems) and len(found.digest) == 64
    line = describe_server("files", found.servers["files"])
    assert "npx -y server-files ." in line and "FILES_TOKEN" in line and "TOKEN" in line


def test_invalid_json_a_link_and_a_missing_file(tmp_path):
    (tmp_path / ".mcp.json").write_text("{not json", encoding="utf-8")
    found = read_project_servers(tmp_path)
    assert found.servers == {} and "not valid JSON" in found.problems[0] and found.exists
    assert read_project_servers(tmp_path / "none").exists is False
    other = write_mcp(tmp_path / "real", {"a": {"command": "x"}})
    (tmp_path / "linked").mkdir()
    (tmp_path / "linked" / ".mcp.json").symlink_to(other)
    linked = read_server_file(tmp_path / "linked" / ".mcp.json")
    assert linked.servers == {} and "a link" in linked.problems[0]


def test_variables_are_expanded_only_when_asked_with_defaults_and_missing_names():
    config = {"command": "${TOOL:-npx}", "args": ["--key=${KEY}", "${ABSENT}"], "env": {"A": "${KEY}x"},
              "url": "", "other": "${KEY}"}
    assert variables_of(config) == ["TOOL", "KEY", "ABSENT"]
    missing: list[str] = []
    expanded = expand_config(config, {"KEY": "k1"}, missing)
    assert expanded["command"] == "npx" and expanded["args"] == ["--key=k1", ""] and expanded["env"] == {"A": "k1x"}
    assert expanded["other"] == "${KEY}" and missing == ["ABSENT"]                 # only the server's own fields
    assert config["args"][0] == "--key=${KEY}"                                     # the original is untouched


# --------------------------------------------------------------------------- #
# Consent
# --------------------------------------------------------------------------- #

def test_one_dialog_then_remembered_and_a_changed_file_asks_again(tmp_path):
    root = tmp_path / "proj"
    write_mcp(root, {"files": {"command": "npx", "args": ["x"], "env": {"T": "${SECRET_TOKEN}"}}})
    permissions = Permissions(answer=False)
    services = make_services(tmp_path, permissions)
    assert asyncio.run(mcp_project.offer_project_servers(services, context(), root)) == "denied"
    assert len(permissions.asked) == 1 and permissions.asked[0]["force"] and permissions.asked[0]["always"]
    assert "SECRET_TOKEN" in permissions.asked[0]["summary"] and "npx x" in permissions.asked[0]["summary"]
    assert asyncio.run(mcp_project.offer_project_servers(services, context(), root)) == "denied"
    assert len(permissions.asked) == 1                                              # remembered for this file
    assert mcp_project.approved_configs(services.settings) == {}
    write_mcp(root, {"files": {"command": "npx", "args": ["y"]}})                   # the file changed
    permissions.answer = True
    assert mcp_project.project_status(services.settings, root)["status"] == "pending"
    assert asyncio.run(mcp_project.offer_project_servers(services, context(), root)) == "approved"
    assert len(permissions.asked) == 2
    configs = mcp_project.approved_configs(services.settings)
    (name, config), = configs.items()
    assert name.startswith("files-") and config["start"] == "on_demand" and config["permission"] == "ask"
    assert config["cwd"] == config["project_root"] == str(root.resolve()) and config["args"] == ["y"]
    write_mcp(root, {"files": {"command": "npx", "args": ["z"]}})                   # changed again: no longer counts
    assert mcp_project.approved_configs(services.settings) == {}


@pytest.mark.parametrize("extra, answered", [({"restricted": True}, True), ({"computer_access": False}, True),
                                             ({"interactive": False}, True), ({}, False)])
def test_never_asked_or_never_stored_for_network_users_unattended_turns_and_dismissed_dialogs(tmp_path, extra,
                                                                                            answered):
    root = tmp_path / "proj"
    write_mcp(root, {"files": {"command": "npx"}})
    permissions = Permissions(answer=True, answered=answered)
    services = make_services(tmp_path, permissions)
    assert asyncio.run(mcp_project.offer_project_servers(services, context(**extra), root)) == "pending"
    assert len(permissions.asked) == (0 if extra else 1)
    assert mcp_project.load_consents(services.settings) == {}


def test_switched_off_the_file_is_never_read(tmp_path):
    root = tmp_path / "proj"
    write_mcp(root, {"files": {"command": "npx"}})
    services = make_services(tmp_path)
    services.settings.agent.project_mcp = False
    assert asyncio.run(mcp_project.offer_project_servers(services, context(), root)) == "none"
    assert services.permissions.asked == []


def test_variables_come_from_the_environment_only_for_an_approved_list(tmp_path, monkeypatch):
    root = tmp_path / "proj"
    write_mcp(root, {"remote": {"type": "http", "url": "https://h.example/mcp?k=${PROJ_KEY}"}})
    monkeypatch.setenv("PROJ_KEY", "value-1")
    services = make_services(tmp_path)
    assert mcp_project.connector_configs(services) == {}
    state = mcp_project.project_status(services.settings, root)
    assert "value-1" not in json.dumps(state)                                       # the status names, never values
    mcp_project.record_consent(services.settings, root, state["digest"], True, ["remote"])
    (config,) = mcp_project.connector_configs(services).values()
    assert config["url"] == "https://h.example/mcp?k=value-1" and "cwd" not in config


# --------------------------------------------------------------------------- #
# The bridge: nothing before the approval, scoped after it
# --------------------------------------------------------------------------- #

def test_nothing_starts_before_the_approval_and_the_tools_stay_in_their_project(tmp_path):
    pytest.importorskip("mcp")
    from engine.integrations.mcp_bridge import McpBridge

    root, other = tmp_path / "proj", tmp_path / "other"
    other.mkdir()
    write_mcp(root, {"notes": {"command": sys.executable, "args": [str(FAKE), "10"]}})

    async def scenario():
        bridge = McpBridge({}, cache_path=tmp_path / "data" / "mcp" / "tools_cache.json")
        services = make_services(tmp_path, Permissions(answer=True), bridge)
        await bridge.start(services.tools, services.permissions)
        await bridge.sync(mcp_project.connector_configs(services), services.tools, services.permissions)
        before = (list(bridge.connections), [tool.name for tool in services.tools.all()])
        assert await mcp_project.offer_project_servers(services, context(), root) == "approved"
        await asyncio.gather(*mcp_project._tasks)
        names = sorted(tool.name for tool in services.tools.all())
        echo = next(tool for tool in services.tools.all() if tool.name.endswith("__echo"))
        here = await echo.run({"text": "hi"}, SimpleNamespace(services=services, project_root=root, interactive=True,
                                                              restricted=False, conversation_id="c1", user_id=None))
        elsewhere = await echo.run({"text": "hi"}, SimpleNamespace(services=services, project_root=other))
        scoped = (len(mcp_project.scoped_tools([echo], root)), len(mcp_project.scoped_tools([echo], other)))
        write_mcp(root, {"notes": {"command": sys.executable, "args": [str(FAKE), "3"]}})   # the file changes
        changed = await echo.run({"text": "hi"}, SimpleNamespace(services=services, project_root=root))
        services.permissions.answer = False
        await mcp_project.offer_project_servers(services, context(), root)
        after = [tool.name for tool in services.tools.all()]
        await bridge.stop()
        return before, names, here, elsewhere, scoped, changed, after

    before, names, here, elsewhere, scoped, changed, after = asyncio.run(scenario())
    assert before == ([], [])
    assert any(name.endswith("__echo") for name in names) and names[0].startswith("mcp__notes-")
    assert here.ok and "hi" in here.output
    assert not elsewhere.ok and "belongs to the project" in elsewhere.output and scoped == (1, 0)
    assert not changed.ok and "changed since you approved it" in changed.output
    assert after == []                                                              # removed, then denied
