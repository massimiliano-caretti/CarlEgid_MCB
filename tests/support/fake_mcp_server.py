"""
A small MCP server built with the official `mcp` SDK, for the bridge tests (tests/unit/integrations/
test_mcp_bridge_protocol.py). The SDK serves both protocol eras: the handshake one (initialize) and the stateless
2026-07-28 one (server/discover, per-request _meta). Run as a script over stdio, or over Streamable HTTP:

    python fake_mcp_server.py <page size>
    python fake_mcp_server.py <page size> http <port>     (endpoint http://127.0.0.1:<port>/mcp)

  tools/list   pages of <page size> tools (nextCursor between pages): read_page (annotations readOnlyHint true, set
               as the SDK's ToolAnnotations object), erase_page (destructiveHint true), echo (no annotations), plus the
               tools added by add_tool
  tools/call   echo -> its "text" argument; add_tool -> adds the tool "extra" and announces it
               (notifications/tools/list_changed: on the session for the handshake era, on the open
               subscriptions/listen streams for 2026-07-28);
               die -> the process exits at once (a server crash); anything else -> an isError result
"""

from __future__ import annotations

import os
import sys

import anyio
import mcp.types as types
from mcp.server.subscriptions import InMemorySubscriptionBus, ListenHandler
from mcp.shared.subscriptions import ToolsListChanged
from mcp.server.lowlevel import NotificationOptions, Server
from mcp.server.stdio import stdio_server

PAGE_SIZE = int(sys.argv[1]) if len(sys.argv) > 1 else 2
BUS = InMemorySubscriptionBus()             # 2026-07-28: change notifications travel on subscriptions/listen streams
SCHEMA = {"type": "object", "properties": {"text": {"type": "string"}}}
TOOLS = [
    types.Tool(name="read_page", description="Reads a page.", input_schema=SCHEMA,
               annotations=types.ToolAnnotations(read_only_hint=True)),
    types.Tool(name="erase_page", description="Clears a page of the notebook.", input_schema=SCHEMA,
               annotations=types.ToolAnnotations(destructive_hint=True)),
    types.Tool(name="echo", description="Echoes the text back.", input_schema=SCHEMA),
    types.Tool(name="add_tool", description="Adds a tool.", input_schema={"type": "object"}),
    types.Tool(name="die", description="Stops the server process.", input_schema={"type": "object"}),
]


async def list_tools(ctx, params: types.PaginatedRequestParams | None) -> types.ListToolsResult:
    start = int(params.cursor) if params is not None and params.cursor else 0
    page = TOOLS[start:start + PAGE_SIZE]
    following = start + PAGE_SIZE
    return types.ListToolsResult(tools=page, next_cursor=str(following) if following < len(TOOLS) else None)


async def call_tool(ctx, params: types.CallToolRequestParams) -> types.CallToolResult:
    arguments = params.arguments or {}
    if params.name == "echo":
        return types.CallToolResult(content=[types.TextContent(type="text", text=str(arguments.get("text", "")))])
    if params.name == "add_tool":
        if not any(tool.name == "extra" for tool in TOOLS):
            TOOLS.append(types.Tool(name="extra", description="Added later.", input_schema={"type": "object"}))
        await ctx.session.send_tool_list_changed()          # the handshake era (dropped by the SDK at 2026-07-28)
        await BUS.publish(ToolsListChanged())               # 2026-07-28
        return types.CallToolResult(content=[types.TextContent(type="text", text="added")])
    if params.name == "die":
        os._exit(3)
    return types.CallToolResult(content=[types.TextContent(type="text", text="no such tool")], is_error=True)


def build() -> Server:
    return Server("fake", version="1.0", on_list_tools=list_tools, on_call_tool=call_tool,
                  on_subscriptions_listen=ListenHandler(BUS))


async def main() -> None:
    server = build()
    async with stdio_server() as (read_stream, write_stream):
        await server.run(read_stream, write_stream, server.create_initialization_options(NotificationOptions(tools_changed=True)))


def main_http(port: int) -> None:
    import uvicorn

    uvicorn.run(build().streamable_http_app(), host="127.0.0.1", port=port, log_level="warning")


if __name__ == "__main__":
    if len(sys.argv) > 3 and sys.argv[2] == "http":
        main_http(int(sys.argv[3]))
    else:
        anyio.run(main)
