"""
The engine side of `carlegid mcp-serve --http` (UNS-25): GET /api/mcp-serve/tools says the HTTP transport's settings
(off by default, 127.0.0.1:8789) and, with ?read_only=true, offers only the tools that change nothing; POST
/api/mcp-serve/key accepts only the owner's keys of scope full or read_only (401 unknown, 403 another user's or another
scope); a call with read_only refuses a tool that can change something even when the settings offer it.
"""

from __future__ import annotations

import asyncio

from fastapi.testclient import TestClient

from engine.integrations import mcp_server
from tests.unit.api.test_artifact_routes import _register
from tests.unit.api.test_web_contracts_owner_devices import _client, _ok


def test_the_http_settings_and_the_read_only_listing(isolated_settings):
    with _client() as client:
        answer = _ok(client.get("/api/mcp-serve/tools"))
        assert answer["http"] == {"enabled": False, "host": "127.0.0.1", "port": 8789, "origins": [],
                                  "allow_network": False, "sessions": 8, "oauth": False, "public_url": ""}
        services = client.app.state.services
        services.settings.integrations["mcp_serve"] = {"tools": ["read_file", "write_file"],
                                                       "allow_modifying": ["write_file"], "http": True,
                                                       "http_origins": "http://localhost:5173"}
        names = {tool["name"] for tool in _ok(client.get("/api/mcp-serve/tools"))["tools"]}
        assert {"read_file", "write_file"} <= names
        read_only = {tool["name"] for tool in _ok(client.get("/api/mcp-serve/tools?read_only=true"))["tools"]}
        assert "read_file" in read_only and "write_file" not in read_only
        assert _ok(client.get("/api/mcp-serve/tools"))["http"]["origins"] == ["http://localhost:5173"]


def test_only_the_owners_full_or_read_only_keys_open_it(isolated_settings):
    with _client() as client:
        keys = client.app.state.services.api_keys
        _, full = keys.create(None, "editor", "full")
        _, read_only = keys.create(None, "reader", "read_only")
        _, chat = keys.create(None, "chat", "chat")
        _register(client, "first")                                    # the owner's account
        visitor = _ok(client.get("/api/auth/me", headers=_register(client, "visitor")))
        _, theirs = keys.create(visitor["user"]["id"], "theirs", "full")
        assert _ok(client.post("/api/mcp-serve/key", json={"key": full}))["read_only"] is False
        checked = _ok(client.post("/api/mcp-serve/key", json={"key": read_only}))
        assert checked["scope"] == "read_only" and checked["read_only"] is True and checked["key_id"]
        assert client.post("/api/mcp-serve/key", json={"key": chat}).status_code == 403
        assert client.post("/api/mcp-serve/key", json={"key": theirs}).status_code == 403
        assert client.post("/api/mcp-serve/key", json={"key": "gk_nothing"}).status_code == 401
        lan = TestClient(client.app, client=("192.168.1.50", 50001))
        assert lan.post("/api/mcp-serve/key", json={"key": full}).status_code in (401, 403)


def test_a_read_only_call_refuses_a_modifying_tool(isolated_settings):
    with _client() as client:
        services = client.app.state.services
        services.settings.integrations["mcp_serve"] = {"tools": ["write_file"], "allow_modifying": ["write_file"]}
        conversation = services.conversations.create_conversation(title="MCP")

        async def emit(event):
            return None

        result = asyncio.run(mcp_server.run_call(services, conversation, None, "write_file",
                                                 {"path": "x.txt", "content": "y"}, emit, read_only=True))
        assert not result.ok and "Unknown tool" in result.output
        assert "write_file" in mcp_server.exposed_tools(services)
