"""
MCP-W in Settings > Connectors (engine/integrations/mcp_web.py, mcp_registry.py, mcp_install.py). Owner only.

  GET  /api/mcp-web/search?q=&limit=     the official registry's servers (how each is reached, what it needs)
  GET  /api/mcp-web/plan?server=&how=    how one would be added and the download size; nothing changes
  POST /api/mcp-web/test                 {url, transport, headers}: a test connection of an address (handshake, tool
                                         list, timing), nothing saved
  POST /api/mcp-web/add                  an address {name, url, transport, headers, permission} or a registry server
                                         {name, server, how, values, permission}, both with agents (the delegated
                                         agents that also get its tools, "*" = all): the keys typed here (values /
                                         headers) are stored 0600 with the connector, never shown again; it starts on
                                         demand and its tools appear at once
Every route answers 409 while MCP-W is off (the chip in the top bar).
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from engine.api.contracts import typed
from engine.api.contracts.engine_admin import McpDiagnosis
from engine.api.contracts.integrations import McpInstallPlan, McpWebSearch
from engine.api.contracts.system import McpServerEntry
from engine.api.dependencies import get_services, require_owner
from engine.core.i18n import msg
from engine.integrations import mcp_install, mcp_registry, mcp_web
from engine.core.service_views import McpAccess, McpTools, SettingsView

router = APIRouter(prefix="/api/mcp-web", tags=["mcp"], dependencies=[Depends(require_owner)])


class TestBody(BaseModel):
    url: str
    transport: str = "streamable-http"
    headers: dict[str, str] = Field(default_factory=dict)


class AddBody(BaseModel):
    name: str = ""
    url: str = ""
    transport: str = "streamable-http"
    headers: dict[str, str] = Field(default_factory=dict)
    server: str = ""
    how: str = ""
    values: dict[str, str] = Field(default_factory=dict)
    permission: str = "ask"
    agents: list[str] = Field(default_factory=list)      # delegated agents that also get its tools ("*" = all)


def _on(services: SettingsView) -> None:
    if not mcp_web.enabled(services.settings):
        raise HTTPException(status_code=409, detail=msg("Agents-W is off (the Agents-W chip in the top bar)"))


def _address_config(body: AddBody | TestBody) -> dict:
    from engine.integrations.mcp_catalog import static_problem
    from engine.integrations.mcp_http import transport_of

    url = body.url.strip()
    if not url.startswith(("http://", "https://")):
        raise HTTPException(status_code=400, detail=msg("The server address must start with http:// or https://"))
    problem = static_problem(url)
    if problem:
        raise HTTPException(status_code=400, detail=msg("Address refused: {reason}", reason=problem))
    config = {"url": url, "transport": transport_of({"transport": body.transport})}
    headers = {k.strip(): v for k, v in body.headers.items() if k.strip() and v.strip()}
    if headers:
        config["headers"] = headers
    return config


async def _candidate(services: SettingsView, server: str):
    try:
        found = await mcp_registry.get(services.settings, server)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=msg("The MCP registry did not answer: {error}", error=str(exc)[:200])) from exc
    if found is None:
        raise HTTPException(status_code=404, detail=msg("Not found in the MCP registry: use the exact name given by find_mcp_servers"))
    return found


@router.get("/search", **typed(McpWebSearch))
async def search(q: str, limit: int = 12, services: SettingsView = Depends(get_services)):
    _on(services)
    try:
        found = await mcp_registry.search(services.settings, q, limit)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=msg("The MCP registry did not answer: {error}", error=str(exc)[:200])) from exc
    return {"servers": [{**item.to_dict(), "plan": mcp_install.plan(item, "", services.settings, True).to_dict()}
                        for item in found]}


@router.get("/plan", **typed(McpInstallPlan))
async def plan(server: str, how: str = "", services: SettingsView = Depends(get_services)):
    _on(services)
    item = await _candidate(services, server)
    found = mcp_install.plan(item, how, services.settings, True)
    if found.how in ("npm", "pypi") and not found.problem:
        found.size_bytes = await mcp_install.size_of(found, services.settings)
    return found.to_dict()


@router.post("/test", **typed(McpDiagnosis))
async def test(body: TestBody, services: McpAccess = Depends(get_services)):
    from engine.core.settings.loading import integration_options
    from engine.integrations.mcp_bridge import diagnose_server

    _on(services)
    return await diagnose_server("mcp-w-test", _address_config(body), oauth=services.mcp_oauth,
                                 options=integration_options(services.settings, "mcp_bridge"))


@router.post("/add", **typed(list[McpServerEntry]))
async def add(body: AddBody, services: McpTools = Depends(get_services)):
    from engine.api.routes.system.system import _reload_connectors

    _on(services)
    permission = "auto" if body.permission == "auto" else "ask"
    if body.server.strip():
        item = await _candidate(services, body.server.strip())
        found = mcp_install.plan(item, body.how.strip().lower(), services.settings, True)
        name = (body.name.strip().lower() or found.name)
        try:
            config = await mcp_install.apply(found, services.settings, body.values)
        except (ValueError, RuntimeError) as exc:
            raise HTTPException(status_code=400, detail=msg("Not added: {error}", error=str(exc)[:400])) from exc
    else:
        name = body.name.strip().lower()
        config = {**_address_config(body), "enabled": True, "start": "on_demand", "source": "mcp_web"}
    config["permission"] = permission
    agents = sorted({a.strip().lower() for a in body.agents if a.strip()})
    if agents:
        config["agents"] = agents
    if name in services.mcp_config.merged_with(services.settings.mcp_servers):
        raise HTTPException(status_code=409, detail=msg("A connector named {name} already exists", name=name))
    try:
        services.mcp_config.add(name, config)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=exc.args[0]) from exc
    return await _reload_connectors(services)
