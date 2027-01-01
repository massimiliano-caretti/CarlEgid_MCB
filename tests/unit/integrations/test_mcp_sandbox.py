"""
A local MCP connector inside the task sandbox (engine/integrations/mcp_sandbox.py): measured live 2026-10-24 with a
probe server (555 ms vs 579 ms to start and list its tools; ~/.ssh and ~/.bashrc invisible, its folder writable).
"""

from __future__ import annotations

import pytest

from engine.integrations import mcp_sandbox


def test_a_connector_without_sandbox_is_unchanged():
    assert mcp_sandbox.wrap({}, "npx", ["-y", "x"], {"TOKEN": "t"}) == ("npx", ["-y", "x"])


def test_the_sandboxed_command_keeps_its_own_key_in_its_environment(tmp_path, monkeypatch):
    from engine.sandbox.core import mounts

    def fake_prefix(mode, workspace, **kwargs):
        assert mode == "task" and kwargs["network"] is True and kwargs["cwd"] == workspace
        return ["bwrap", "--ro-bind", "/", "/", "--unsetenv", "GITHUB_TOKEN", "--unsetenv", "OTHER_SECRET", "--chdir",
                str(workspace)]

    monkeypatch.setattr(mounts, "sandbox_prefix", fake_prefix)
    command, args = mcp_sandbox.wrap({"sandbox": True, "cwd": str(tmp_path)}, "node", ["server.js"],
                                     {"GITHUB_TOKEN": "ghp_x"})
    assert command == "bwrap" and args[-2:] == ["node", "server.js"]
    assert "GITHUB_TOKEN" not in args and "ghp_x" not in args and "OTHER_SECRET" in args


def test_no_isolation_means_no_start(tmp_path, monkeypatch):
    from engine.sandbox.core import mounts

    monkeypatch.setattr(mounts, "sandbox_prefix", lambda *a, **k: [])
    with pytest.raises(mcp_sandbox.SandboxUnavailable):
        mcp_sandbox.wrap({"sandbox": True, "cwd": str(tmp_path)}, "node", [], {})
    with pytest.raises(mcp_sandbox.SandboxUnavailable):
        mcp_sandbox.wrap({"sandbox": True}, "node", [], {})


def test_a_connector_given_to_agents_reaches_their_runs():
    import types

    from engine.integrations.mcp_remote_tool import agent_mcp_tools

    def tool(name, group, agents=None):
        config = {"agents": agents} if agents is not None else {}
        return types.SimpleNamespace(name=name, group=group, _connection=types.SimpleNamespace(config=config))

    tools = [tool("mcp__parallel__web_search", "mcp", ["mlresearch"]), tool("mcp__maps__route", "mcp", ["*"]),
             tool("mcp__github__issues", "mcp"), tool("read_file", "files", ["mlresearch"])]
    registry = types.SimpleNamespace(select=lambda computer_access=True: tools)
    assert [t.name for t in agent_mcp_tools(registry, "mlresearch")] == ["mcp__parallel__web_search", "mcp__maps__route"]
    assert [t.name for t in agent_mcp_tools(registry, "travel")] == ["mcp__maps__route"]
