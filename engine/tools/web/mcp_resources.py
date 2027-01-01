"""
mcp_resources: the resources and prompts of a connected MCP server (resources/list, resources/read, prompts/list,
prompts/get; the client side used only tools until 2026-10-24, MCP-W). Read-only: listing and reading never change
anything on the server. A server that does not offer them answers so. Keyword-only (offered when the request speaks of
MCP / connectors / resources), like the MCP-W tools.
Text is returned as text (cut at the tool output limit); a binary resource is described (its type and size), not
dumped. Results are untrusted content written by the server's authors (the "mcp" group's injection guard applies).
"""

from __future__ import annotations

import asyncio
from contextlib import nullcontext
from typing import Any

from engine.core.i18n import msg
from engine.tools.framework.base import Tool, ToolContext, ToolResult, truncate
from engine.tools.framework.definition import ToolAnnotations
from engine.core.service_views import McpAccess

ACTIONS = ("list_resources", "list_resource_templates", "read_resource", "list_prompts", "get_prompt")
MAX_PAGES = 20                   # cursor pages read for one listing (MCP pagination)


def _field(item: Any, *names: str, default: Any = None) -> Any:
    for name in names:
        value = getattr(item, name, None) if not isinstance(item, dict) else item.get(name)
        if value is not None:
            return value
    return default


def _refusal(connection: Any, context: ToolContext) -> str:
    """A project-scoped or chat-scoped server answers only there, as its tools do (mcp_remote_tool.McpTool.run)."""
    config = getattr(connection, "config", None)
    if config is None:
        return ""
    from engine.integrations.mcp_chat import call_refusal as chat_refusal
    from engine.integrations.mcp_project import call_refusal
    return (call_refusal(config, getattr(context, "project_root", None))
            or chat_refusal(config, getattr(context, "conversation_id", None)))


async def _all_pages(lister: Any, *fields: str) -> list:
    """Every item of a paginated MCP listing (nextCursor), at most MAX_PAGES pages."""
    import mcp.types as types

    items: list = []
    cursor, seen = None, set()
    for _ in range(MAX_PAGES):
        page = await lister(params=types.PaginatedRequestParams(cursor=cursor) if cursor else None)
        items.extend(_field(page, *fields, default=[]) or [])
        cursor = _field(page, "next_cursor", "nextCursor")
        if not cursor or cursor in seen:             # the last page (or a server that repeats a cursor)
            break
        seen.add(cursor)
    return items


class McpResourcesTool(Tool):
    name = "mcp_resources"
    read_only = True
    group = "mcp"
    keyword_only = True
    description = "Lists or reads a connected MCP server's resources, resource templates and prompts. Read-only."
    input_schema = {
        "type": "object",
        "properties": {
            "server": {"type": "string", "description": "Connector name (as in mcp__<name>__ tools)"},
            "action": {"type": "string", "description": ", ".join(ACTIONS)},
            "uri": {"type": "string", "description": "read_resource: the resource URI"},
            "prompt": {"type": "string", "description": "get_prompt: the prompt name"},
            "arguments": {"type": "object", "description": "get_prompt: its arguments", "additionalProperties": {"type": "string"}},
        },
        "required": ["server", "action"],
    }
    annotations = ToolAnnotations(read_only_hint=True, open_world_hint=True)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.core.platform import net_activity
        from engine.integrations.mcp_remote_tool import remote_server_address

        services: McpAccess = context.services
        bridge = getattr(services, "mcp", None)
        server, action = str(arguments.get("server") or "").strip(), str(arguments.get("action") or "").strip()
        if action not in ACTIONS:
            return ToolResult.failure(f"action: one of {', '.join(ACTIONS)}")
        connection = next((c for c in getattr(bridge, "connections", []) or [] if c.name == server), None)
        if connection is None:
            return ToolResult.failure(msg("Connector not found"))
        refusal = _refusal(connection, context)            # the same scope as its tools: project, chat (MCP-P, MCP-C)
        if refusal:
            return ToolResult.failure(refusal)
        from engine.integrations import mcp_breaker
        from engine.integrations.mcp_remote_tool import call_timeout
        wait = mcp_breaker.acquire(server)
        if wait:
            return ToolResult.failure(f"MCP server {server} is not answering (it failed several times in a row): not "
                                      f"called again for {max(1, round(wait))} s.")
        failed: bool | None = None
        try:
            ensure = getattr(connection, "ensure_session", None)
            session = await ensure() if ensure is not None else connection.session
            if session is None:
                failed = True
                return ToolResult.failure(f"MCP server {server} not connected")
            remote = bool(remote_server_address(connection.config))
            limit = services.settings.agent.max_tool_output_chars
            try:
                with net_activity.using(f"{server}: {action}", kind="mcp") if remote else nullcontext():
                    text = await asyncio.wait_for(self._do(session, action, arguments), timeout=call_timeout(connection))
            except asyncio.TimeoutError:
                failed = True
                return ToolResult.failure(f"MCP server {server}: no answer within {call_timeout(connection):g} s")
            except Exception as exc:  # noqa: BLE001 - a server without the capability, a JSON-RPC error
                error = getattr(exc, "error", None)
                failed = error is None                     # a JSON-RPC error: the server answered
                detail = _field(error, "message") or f"{type(exc).__name__}: {exc}"
                return ToolResult.failure(f"MCP server {server}: {str(detail)[:300]}")
            failed = False
            return ToolResult(truncate(text or "(empty)", limit))
        finally:
            if failed is None:
                mcp_breaker.release(server)
            else:
                mcp_breaker.record(server, failed)

    async def _do(self, session: Any, action: str, arguments: dict) -> str:
        if action == "list_resources":
            items = await _all_pages(session.list_resources, "resources")
            return "\n".join(f"- {_field(r, 'uri')} {_field(r, 'name', default='')}: {_field(r, 'description', default='')}"[:300]
                             for r in items) or "(no resources)"
        if action == "list_resource_templates":
            items = await _all_pages(session.list_resource_templates, "resource_templates", "resourceTemplates")
            return "\n".join(f"- {_field(r, 'uri_template', 'uriTemplate')} {_field(r, 'name', default='')}: "
                             f"{_field(r, 'description', default='')}"[:300] for r in items) or "(no resource templates)"
        if action == "read_resource":
            result = await session.read_resource(str(arguments.get("uri") or ""))
            parts = []
            for item in _field(result, "contents", default=[]) or []:
                text = _field(item, "text")
                if text is not None:
                    parts.append(str(text))
                else:
                    blob = _field(item, "blob", default="") or ""
                    parts.append(f"[binary {_field(item, 'mime_type', 'mimeType', default='')} ~{len(blob) * 3 // 4} bytes]")
            return "\n".join(parts)
        if action == "list_prompts":
            items = await _all_pages(session.list_prompts, "prompts")
            return "\n".join(f"- {_field(p, 'name')}: {_field(p, 'description', default='')} (arguments: "
                             f"{', '.join(_field(a, 'name') for a in _field(p, 'arguments', default=[]) or []) or 'none'})"[:300]
                             for p in items) or "(no prompts)"
        result = await session.get_prompt(str(arguments.get("prompt") or ""),
                                          {str(k): str(v) for k, v in (arguments.get("arguments") or {}).items()})
        lines = []
        for message in _field(result, "messages", default=[]) or []:
            content = _field(message, "content")
            lines.append(f"{_field(message, 'role', default='')}: {_field(content, 'text', default=str(content))}")
        return "\n".join(lines)


__all__ = ["ACTIONS", "McpResourcesTool"]
