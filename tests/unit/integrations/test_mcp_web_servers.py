"""
The web agents of the Agents-W chip (engine/integrations/mcp_web_servers.py, GET /api/system/mcp-web): Parallel
Search, the registry and every remote connector, with how each is reached and its live state from the MCP uses
(engine/core/platform/net_activity.py mcp_sources: "<server>: <tool>" split per server, last use per server).
"""

from __future__ import annotations

import types

import pytest
from fastapi.testclient import TestClient

from engine.core.platform import net_activity as na
from engine.integrations import mcp_web, mcp_web_servers


@pytest.fixture(autouse=True)
def clean():
    na.reset()
    yield
    na.reset()


def _settings(**section):
    return types.SimpleNamespace(integrations={"mcp_web": section})


def test_mcp_sources_split_the_uses_per_server_and_keep_the_last_use():
    with na.using("Parallel Search: web_search_preview", kind="mcp"):
        token = na.begin("weather: forecast", tool=True, kind="mcp")
        sources = na.mcp_sources()
        assert sources["Parallel Search"] == {"active": True, "what": ["web_search_preview"], "last_at": None}
        assert sources["weather"]["what"] == ["forecast"]
        na.end(token)
    with na.using("MCP registry", kind="mcp"):
        assert na.mcp_sources()["MCP registry"] == {"active": True, "what": [], "last_at": None}
    with na.using("it.wikipedia.org"):                              # a web use is not an MCP server
        pass
    sources = na.mcp_sources()
    assert set(sources) == {"Parallel Search", "weather", "MCP registry"}
    assert all(not s["active"] and s["what"] == [] and s["last_at"] for s in sources.values())


def test_listing_states_reach_and_only_remote_connectors():
    connectors = [
        {"name": "weather", "config": {"url": "https://weather.example.com/mcp?key=secret", "source": "mcp_web"},
         "status": "connected", "tools": 3},
        {"name": "old", "config": {"url": "https://old.example.com/sse", "transport": "sse", "enabled": False},
         "status": "disabled"},
        {"name": "files", "config": {"command": "npx"}, "status": "connected"},          # a local program
        {"name": "here", "config": {"url": "http://127.0.0.1:9000/mcp"}, "status": "connected"},
    ]
    token = na.begin("weather: forecast", tool=True, kind="mcp")
    view = mcp_web_servers.listing(_settings(), connectors, now=100.0)
    na.end(token)
    by = {agent["id"]: agent for agent in view["agents"]}
    assert view["enabled"] is True and view["now"] == 100.0
    assert list(by) == ["search", "registry", "connector:old", "connector:weather"]
    assert by["search"]["reach"] == "search.parallel.ai · streamable-http" and by["search"]["state"] == "idle"
    assert by["registry"]["reach"] == "registry.modelcontextprotocol.io · https"
    weather = by["connector:weather"]
    assert weather["state"] == "in_use" and weather["doing"] == ["forecast"] and weather["tools"] == 3
    assert "secret" not in weather["reach"] and weather["source"] == "mcp_web"
    assert by["connector:old"]["state"] == "off" and by["connector:old"]["reach"] == "old.example.com · sse"
    later = {a["id"]: a for a in mcp_web_servers.listing(_settings(), connectors)["agents"]}
    assert later["connector:weather"]["state"] == "idle" and later["connector:weather"]["last_at"]


def test_switch_off_and_ddgs_search_turn_parallel_and_registry_off():
    off = {a["id"]: a["state"] for a in mcp_web_servers.listing(_settings(enabled=False))["agents"]}
    assert off == {"search": "off", "registry": "off"}
    ddgs = {a["id"]: a["state"] for a in mcp_web_servers.listing(_settings(search="ddgs"))["agents"]}
    assert ddgs == {"search": "off", "registry": "idle"}


def test_route_answers_the_owner_under_its_contract(isolated_settings, monkeypatch):
    from engine.main import create_app

    monkeypatch.setattr(mcp_web, "enabled", lambda settings: True)
    with TestClient(create_app(), client=("127.0.0.1", 50000)) as client:
        client.app.state.services.mcp_config.add("weather", {"url": "https://weather.example.com/mcp", "enabled": False,
                                                              "source": "mcp_web"})
        with na.using("Parallel Search: web_search_preview", kind="mcp"):
            response = client.get("/api/system/mcp-web")
        assert response.status_code == 200, response.text[:300]
        by = {agent["id"]: agent for agent in response.json()["agents"]}
        assert by["search"]["state"] == "in_use" and by["search"]["doing"] == ["web_search_preview"]
        assert by["connector:weather"]["state"] == "off"
