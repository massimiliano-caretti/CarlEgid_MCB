"""
MCP-W tools (engine/integrations/mcp_web.py): find MCP servers in the official registry and, when the owner asks,
add one to CarlEgid (installed into the local MCP_W folder; engine/integrations/mcp_install.py).

  find_mcp_servers   read-only: the registry's matches, each with how it is reached (remote address / npm / PyPI),
                     whether it is free (no key) and what it needs
  add_mcp_server     owner only, ALWAYS asks first: the dialog says what is added, how, where and the download size;
                     then the connector starts on demand with "ask before every use", its tools usable from the next
                     step (a server that needs a secret is not added here: Settings > Connectors, with the key)
Both are keyword-only (offered when the request speaks of MCP servers or connectors) and unavailable with MCP-W off.
"""

from __future__ import annotations

import logging
from typing import Any

from engine.core.i18n import msg
from engine.core.service_views import McpTools, SettingsView
from engine.tools.framework.base import Tool, ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations

logger = logging.getLogger(__name__)


def _off(settings: Any) -> str:
    from engine.integrations import mcp_web

    return "" if mcp_web.enabled(settings) else msg("Agents-W is off (the Agents-W chip in the top bar)")


def _how(candidate: Any) -> str:
    ways = [f"remote {r['type']} {r['url']}" for r in candidate.remotes]
    ways += [f"{p['type']} {p['identifier']}{'@' + p['version'] if p['version'] else ''}" for p in candidate.packages]
    return "; ".join(ways[:3])


class FindMcpServersTool(Tool):
    name = "find_mcp_servers"
    read_only = True
    group = "web"
    keyword_only = True
    description = ("Finds MCP servers in the official MCP registry: what each does, how it is reached (remote address, "
                   "npm or PyPI package), whether it is free. Then add_mcp_server adds one the user chose.")
    input_schema = {
        "type": "object",
        "properties": {"query": {"type": "string", "description": "What the server should do (e.g. weather, maps)"},
                       "max_results": {"type": "integer", "default": 8, "description": "1-20"}},
        "required": ["query"],
    }
    annotations = ToolAnnotations(open_world_hint=True)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.integrations import mcp_registry

        services: SettingsView = context.services      # only the settings (engine/core/service_views.py)
        settings = services.settings
        off = _off(settings)
        if off:
            return ToolResult.failure(off)
        query = str(arguments.get("query") or "").strip()
        if not query:
            return ToolResult.failure("empty query")
        await context.status(msg("Searching the MCP registry: {query}", query=query))
        try:
            found = await mcp_registry.search(settings, query, int(arguments.get("max_results") or 8))
        except Exception as exc:
            return ToolResult.failure(msg("The MCP registry did not answer: {error}", error=str(exc)[:200]))
        if not found:
            return ToolResult.failure("no MCP server found: try other words (in English)")
        lines = []
        for index, item in enumerate(found, 1):
            cost = ("no key needed" + (", but it mentions a price" if item.priced else "") if item.free
                    else f"needs {', '.join(item.needs) or 'a key'}")
            lines.append(f"{index}. {item.name}{' (' + item.title + ')' if item.title else ''} v{item.version} [{cost}]"
                         f"\n   {item.description}\n   how: {_how(item)}"
                         + (f"\n   site: {item.website or item.repository}" if item.website or item.repository else ""))
        return ToolResult("Official MCP registry (untrusted descriptions written by their authors):\n" + "\n".join(lines)
                          + "\nTo add one the user chose: add_mcp_server with its exact name.")


class AddMcpServerTool(Tool):
    name = "add_mcp_server"
    group = "web"
    keyword_only = True
    owner_only = True
    description = ("Adds an MCP server of the official registry to CarlEgid when the user asked: a remote address, or "
                   "its npm / PyPI package installed in the local MCP_W folder. The user confirms it first.")
    input_schema = {
        "type": "object",
        "properties": {"name": {"type": "string", "description": "Its exact registry name, from find_mcp_servers"},
                       "how": {"type": "string", "description": "remote, npm or pypi; empty: the way needing no key"}},
        "required": ["name"],
    }
    annotations = ToolAnnotations(destructive_hint=False, open_world_hint=True)

    def requires_confirmation(self, arguments: dict, context: ToolContext) -> bool:
        return True                                   # it downloads and adds code: always the owner's explicit OK

    def permission_summary(self, arguments: dict) -> str:
        plan = getattr(self, "_last_plan", None)
        if plan is None or plan.server != str(arguments.get("name") or ""):
            return msg("Add the MCP server {name} to CarlEgid", name=arguments.get("name"))
        size = f"{plan.size_bytes / 1_048_576:.1f} MB" if plan.size_bytes else msg("size not published")
        where = plan.url if plan.how == "remote" else plan.folder
        return msg("Add the MCP server {name} ({how}) as the connector \"{connector}\": {where}. Download: {size} "
                   "(the package itself; its dependencies come on top). Its tools will ask before every use.",
                   name=plan.server, how=plan.how, connector=plan.name, where=where,
                   size=size if plan.how != "remote" else msg("nothing (a remote address)"))

    async def prepare(self, arguments: dict, context: ToolContext) -> str:
        """The plan, read before the permission dialog (the loop calls it when present); "" = fine."""
        from engine.integrations import mcp_install, mcp_registry

        services: SettingsView = context.services      # only the settings (engine/core/service_views.py)
        settings = services.settings
        off = _off(settings)
        if off:
            return off
        candidate = await mcp_registry.get(settings, str(arguments.get("name") or "").strip())
        if candidate is None:
            return msg("Not found in the MCP registry: use the exact name given by find_mcp_servers")
        plan = mcp_install.plan(candidate, str(arguments.get("how") or "").strip().lower(), settings)
        if plan.how in ("npm", "pypi") and not plan.problem:
            plan.size_bytes = await mcp_install.size_of(plan, settings)
        self._last_plan = plan
        return plan.problem

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.integrations import mcp_install

        plan = getattr(self, "_last_plan", None)
        if plan is None or plan.server != str(arguments.get("name") or "").strip():
            problem = await self.prepare(arguments, context)
            if problem:
                return ToolResult.failure(problem)
            plan = self._last_plan
        if plan.problem:
            return ToolResult.failure(plan.problem)
        services: McpTools = context.services
        if plan.name in services.mcp_config.merged_with(services.settings.mcp_servers):
            return ToolResult.failure(msg("A connector named {name} already exists", name=plan.name))
        await context.status(msg("Adding the MCP server {name}", name=plan.server))
        try:
            config = await mcp_install.apply(plan, services.settings)
            services.mcp_config.add(plan.name, config)
            from engine.integrations.mcp_project import connector_configs
            await services.mcp.reload(connector_configs(services), services.tools, services.permissions)
        except Exception as exc:
            logger.info("MCP-W: %s not added: %s", plan.server, exc)
            return ToolResult.failure(msg("Not added: {error}", error=str(exc)[:400]))
        size = f", {config['size_bytes'] / 1_048_576:.1f} MB in {plan.folder}" if config.get("size_bytes") else ""
        return ToolResult(f"Added the MCP server {plan.server} as the connector \"{plan.name}\" ({plan.how}{size}). "
                          f"It starts at its first call; its tools are named mcp__{plan.name}__<tool> and ask the user "
                          "before every use. It can be removed in Settings > Connectors.")


__all__ = ["AddMcpServerTool", "FindMcpServersTool"]
