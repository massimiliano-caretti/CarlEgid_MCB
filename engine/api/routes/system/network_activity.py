"""
The WEB and Agents-W chips, MCP-W inside (engine/core/platform/net_activity.py, engine/integrations/mcp_web.py). Owner only.

  GET /api/system/network   {active, recent, what, since, last_at, mcp: {active, recent, what, last_at}, mcp_enabled,
                            blocked (this user's WEB button: engine/api/routes/system/network_block.py),
                            attempts {count, last}: what the button stopped for him (net_attempts.py)}
                            one request a second feeds both chips (WEB lit while online, MCP-W's light while it is used)
  PUT /api/system/mcp-web   {enabled}: the MCP-W switch, applied at once and saved for the next starts
  GET /api/system/mcp-web   {enabled, now, agents}: the web agents of the Agents-W chip (the MCP servers of the
                            Internet: Parallel Search, the registry, the remote connectors) with their live state
                            (engine/integrations/mcp_web_servers.py); asked while its list is open, no connection made
"""

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from engine.api.contracts import typed
from engine.api.contracts.system import NetworkActivity, WebAgents
from engine.api.dependencies import current_user_id, get_services, require_owner
from engine.core.platform import net_activity, net_attempts, net_block
from engine.core.service_views import McpAccess, SettingsView
from engine.integrations import mcp_web, mcp_web_servers

router = APIRouter(prefix="/api/system", tags=["system"], dependencies=[Depends(require_owner)])


class McpWebBody(BaseModel):
    enabled: bool


@router.get("/network", **typed(NetworkActivity))
async def network_activity(services: SettingsView = Depends(get_services),
                           user_id: str | None = Depends(current_user_id)):
    return {**net_activity.snapshot(), "mcp_enabled": mcp_web.enabled(services.settings),
            "blocked": net_block.blocked_for(user_id), "attempts": net_attempts.summary(net_block.user_key(user_id))}


@router.put("/mcp-web", **typed(NetworkActivity))
async def set_mcp_web(body: McpWebBody, services: SettingsView = Depends(get_services),
                      user_id: str | None = Depends(current_user_id)):
    mcp_web.set_enabled(services.settings, body.enabled)
    return {**net_activity.snapshot(), "mcp_enabled": mcp_web.enabled(services.settings),
            "blocked": net_block.blocked_for(user_id), "attempts": net_attempts.summary(net_block.user_key(user_id))}


@router.get("/mcp-web", **typed(WebAgents))
async def web_agents(services: McpAccess = Depends(get_services)):
    running = list(getattr(services.mcp, "connections", None) or [])
    connectors = [{"name": c.name, "config": getattr(c, "config", None) or {}, "status": c.status,
                   "tools": len(getattr(c, "tools", None) or [])} for c in running]
    if services.mcp_config is not None:                 # configured but not running (added disabled, say)
        names = {c["name"] for c in connectors}
        connectors += [{"name": name, "config": config, "status": "" if config.get("enabled", True) else "disabled"}
                       for name, config in services.mcp_config.merged_with(services.settings.mcp_servers).items()
                       if name not in names and isinstance(config, dict)]
    return mcp_web_servers.listing(services.settings, connectors)
