"""
MCP-W (the owner, 2026-10-24): find MCP servers in the official registry and add one on request into MCP_W.
Registry entries as the API returns them (shapes copied from registry.modelcontextprotocol.io v0.1, 2026-10-24).
"""

from __future__ import annotations

import asyncio
import json
import types

import pytest

from engine.integrations import mcp_install, mcp_registry

FREE_REMOTE = {"server": {"name": "ai.precip/weather", "title": "Precip", "version": "1.0.0",
                          "description": "Weather history, nowcasts, forecasts.", "websiteUrl": "https://precip.ai",
                          "remotes": [{"type": "streamable-http", "url": "https://api.precip.ai/mcp"}]},
               "_meta": {"io.modelcontextprotocol.registry/official": {"status": "active", "publishedAt": "2026-10-19T18:43:45Z"}}}
KEYED_REMOTE = {"server": {"name": "ai.smithery/nws", "version": "1.0.0", "remotes": [
    {"type": "streamable-http", "url": "https://server.smithery.ai/nws/mcp",
     "headers": [{"name": "Authorization", "isRequired": True, "isSecret": True, "value": "Bearer {key}"}]}]}}
NPM = {"server": {"name": "io.github.someone/files-mcp", "version": "0.1.9", "packages": [
    {"registryType": "npm", "identifier": "@acme/files-mcp", "version": "0.1.9", "transport": {"type": "stdio"},
     "environmentVariables": [{"name": "WORKSPACE_ROOT", "isRequired": True, "default": "/tmp/ws"}]}]}}
OCI_ONLY = {"server": {"name": "io.x/docker-only", "version": "1", "packages": [
    {"registryType": "oci", "identifier": "x/y:latest", "transport": {"type": "stdio"}}]}}
DELETED = {**FREE_REMOTE, "_meta": {"io.modelcontextprotocol.registry/official": {"status": "deleted"}}}


def test_entries_say_how_they_are_reached_and_what_they_need():
    free = mcp_registry.candidate(FREE_REMOTE)
    assert free.free and free.needs == [] and free.remotes[0]["url"] == "https://api.precip.ai/mcp"
    assert free.published == "2026-10-19"
    keyed = mcp_registry.candidate(KEYED_REMOTE)
    assert not keyed.free and keyed.needs == ["Authorization"]
    package = mcp_registry.candidate(NPM)
    assert package.free and package.packages[0]["identifier"] == "@acme/files-mcp"
    assert mcp_registry.candidate(DELETED) is None and mcp_registry.candidate({"server": {}}) is None
    priced = {"server": {**FREE_REMOTE["server"], "description": "Marine weather: NOAA buoys. $0.01/query."}}
    assert mcp_registry.candidate(priced).priced and not free.priced


def test_the_plan_prefers_a_free_remote_and_never_takes_secrets(tmp_path):
    settings = types.SimpleNamespace(integrations={}, paths=types.SimpleNamespace(data_dir=tmp_path))
    remote = mcp_install.plan(mcp_registry.candidate(FREE_REMOTE), "", settings)
    assert (remote.how, remote.name, remote.url, remote.problem) == ("remote", "weather", "https://api.precip.ai/mcp", "")
    keyed = mcp_install.plan(mcp_registry.candidate(KEYED_REMOTE), "", settings)
    assert "Settings > Connectors" in keyed.problem and "Authorization" in keyed.problem
    package = mcp_install.plan(mcp_registry.candidate(NPM), "npm", settings)
    assert package.folder == str(tmp_path / "MCP_W" / "files-mcp") and package.notes == ["WORKSPACE_ROOT=/tmp/ws"]
    assert "container" in mcp_install.plan(mcp_registry.candidate(OCI_ONLY), "", settings).problem
    assert mcp_install.connector_name("io.github.Owner/9-Weather_Server!") == "m-9-weather_server"


def test_a_remote_server_is_added_without_downloading_anything(tmp_path):
    plan = mcp_install.plan(mcp_registry.candidate(FREE_REMOTE), "", None)
    config = asyncio.run(mcp_install.apply(plan, None))
    assert config["url"] == "https://api.precip.ai/mcp" and config["permission"] == "ask"
    assert config["start"] == "on_demand" and config["source"] == "mcp_registry" and "command" not in config


def test_the_registry_search_is_cached(monkeypatch, tmp_path):
    calls = []

    async def fake_get(settings, path):
        calls.append(path)
        return {"servers": [FREE_REMOTE, KEYED_REMOTE, DELETED]}

    mcp_registry.forget()
    monkeypatch.setattr(mcp_registry, "_get", fake_get)
    settings = types.SimpleNamespace(integrations={}, paths=types.SimpleNamespace(data_dir=tmp_path))
    found = asyncio.run(mcp_registry.search(settings, "weather", 5))
    assert [c.name for c in found] == ["ai.precip/weather", "ai.smithery/nws"]
    assert "version=latest" in calls[0] and "search=weather" in calls[0]
    asyncio.run(mcp_registry.search(settings, "Weather", 5))
    assert len(calls) == 1                                    # cached
    mcp_registry.forget()


def test_the_tools_find_and_add_through_the_permission_path(services, tmp_path, monkeypatch):
    from engine.tools.framework.base import ToolContext
    from engine.tools.web.mcp_web_tools import AddMcpServerTool, FindMcpServersTool

    services.settings.integrations["mcp_web"] = {"enabled": True}

    async def fake_search(settings, query, limit=8):
        return [mcp_registry.candidate(FREE_REMOTE), mcp_registry.candidate(KEYED_REMOTE)]

    async def fake_get(settings, name):
        return mcp_registry.candidate(FREE_REMOTE if name == "ai.precip/weather" else KEYED_REMOTE)

    reloads = []

    async def fake_reload(servers, tools, permissions):
        reloads.append(sorted(servers))

    monkeypatch.setattr(mcp_registry, "search", fake_search)
    monkeypatch.setattr(mcp_registry, "get", fake_get)
    monkeypatch.setattr(services, "mcp", types.SimpleNamespace(reload=fake_reload))

    async def emit(event):
        pass

    context = ToolContext(conversation_id="c1", model_name="m", services=services, emit=emit)
    found = asyncio.run(FindMcpServersTool().run({"query": "weather"}, context))
    assert found.ok and "ai.precip/weather (Precip) v1.0.0 [no key needed]" in found.output
    assert "needs Authorization" in found.output
    tool = AddMcpServerTool()
    assert tool.requires_confirmation({"name": "ai.precip/weather"}, context)
    assert asyncio.run(tool.prepare({"name": "ai.precip/weather"}, context)) == ""
    assert "https://api.precip.ai/mcp" in tool.permission_summary({"name": "ai.precip/weather"})
    added = asyncio.run(tool.run({"name": "ai.precip/weather"}, context))
    assert added.ok and "mcp__weather__" in added.output and reloads and "weather" in reloads[-1]
    assert services.mcp_config.load()["weather"]["url"] == "https://api.precip.ai/mcp"
    assert "Settings > Connectors" in asyncio.run(tool.prepare({"name": "ai.smithery/nws"}, context))
    services.settings.integrations["mcp_web"] = {"enabled": False}
    assert not asyncio.run(FindMcpServersTool().run({"query": "weather"}, context)).ok


def test_the_mcp_w_switch_route(services, tmp_path):
    from engine.api.routes.system import network_activity

    services.settings.paths.data_dir = tmp_path
    view = asyncio.run(network_activity.set_mcp_web(network_activity.McpWebBody(enabled=False), services))
    assert view["mcp_enabled"] is False and json.loads((tmp_path / "mcp_web.json").read_text()) == {"enabled": False}
    assert asyncio.run(network_activity.network_activity(services))["mcp_enabled"] is False
    assert "mcp" in view and set(view["mcp"]) == {"active", "recent", "what", "last_at"}


def test_settings_routes_search_plan_and_add(services, tmp_path, monkeypatch):
    from fastapi import HTTPException

    from engine.api.routes.integrations import mcp_web as routes

    services.settings.integrations["mcp_web"] = {"enabled": True}
    services.settings.paths.data_dir = tmp_path

    async def fake_search(settings, query, limit=8):
        return [mcp_registry.candidate(FREE_REMOTE), mcp_registry.candidate(KEYED_REMOTE)]

    async def fake_get(settings, name):
        return mcp_registry.candidate(KEYED_REMOTE if "smithery" in name else FREE_REMOTE)

    async def fake_reload(servers, tools, permissions):
        return None

    monkeypatch.setattr(mcp_registry, "search", fake_search)
    monkeypatch.setattr(mcp_registry, "get", fake_get)
    monkeypatch.setattr(services, "mcp", types.SimpleNamespace(reload=fake_reload, status=lambda: []))
    found = asyncio.run(routes.search("weather", 12, services))["servers"]
    assert found[1]["plan"]["secrets"] == ["Authorization"] and found[1]["plan"]["problem"] == ""   # typed in Settings
    plan = asyncio.run(routes.plan("ai.smithery/nws", "", services))
    assert plan["how"] == "remote" and plan["secrets"] == ["Authorization"]
    try:
        asyncio.run(routes.add(routes.AddBody(server="ai.smithery/nws"), services))     # the key was not typed
    except HTTPException as exc:
        assert exc.status_code == 400 and "Authorization" in str(exc.detail)
    monkeypatch.setattr("engine.api.routes.system.system._reload_connectors", lambda services: asyncio.sleep(0))
    asyncio.run(routes.add(routes.AddBody(server="ai.smithery/nws", values={"Authorization": "Bearer k"}), services))
    asyncio.run(routes.add(routes.AddBody(name="parallel", url="https://search.parallel.ai/mcp", transport="sse",
                                          headers={"Authorization": "Bearer free"}), services))
    saved = services.mcp_config.load()
    assert saved["nws"]["headers"] == {"Authorization": "Bearer k"} and saved["nws"]["permission"] == "ask"
    assert saved["parallel"]["transport"] == "sse" and saved["parallel"]["start"] == "on_demand"
    from engine.integrations.mcp_catalog import masked
    assert masked(saved["parallel"])["headers"] == {"Authorization": "••••••"} or "Bearer" not in json.dumps(masked(saved["parallel"]))
    services.settings.integrations["mcp_web"] = {"enabled": False}
    try:
        asyncio.run(routes.search("weather", 12, services))
        raise AssertionError("MCP-W off must refuse")
    except HTTPException as exc:
        assert exc.status_code == 409


def test_headers_and_the_sse_transport_reach_the_client(monkeypatch):
    pytest.importorskip("mcp")
    import contextlib

    import mcp.client.sse as sse

    from engine.integrations import mcp_http

    captured = {}

    @contextlib.asynccontextmanager
    async def fake_sse(url, headers=None, auth=None, httpx_client_factory=None, **kwargs):
        captured.update(url=url, headers=headers, client=httpx_client_factory())
        yield ("read", "write")

    monkeypatch.setattr(sse, "sse_client", fake_sse)
    for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
        monkeypatch.delenv(name, raising=False)

    async def go():
        config = {"url": "https://example.com/sse", "transport": "SSE",
                  "headers": {"Authorization": "Bearer x", "Host": "evil", "X-Bad": "a\nb"}}
        async with mcp_http.http_transport(config) as streams:
            assert streams == ("read", "write")
    asyncio.run(go())
    from engine.core.platform import pinned_http

    assert captured["headers"] == {"Authorization": "Bearer x"}
    assert isinstance(captured["client"]._transport, pinned_http._httpx2_class())         # checked and pinned
