"""
A small MCP server built with the official `mcp` SDK that asks its client back, for the client-feature tests
(tests/unit/integrations/test_mcp_client_features.py), over stdio, in both protocol eras: at the handshake revisions
it sends server-to-client requests during the call; at 2026-07-28 it returns input_required and reads the answers
from the retried call (SEP-2322).

    python fake_mcp_asking_server.py

  ask_model  sampling/createMessage "Say hi" -> "model said: <text>"
  ask_user   elicitation/create, a form {name (required), age (integer), color (red | blue)}
             -> "user: <action> <content as JSON>"
  open_page  elicitation/create in URL mode -> "page: <action>"
  roots      roots/list -> the root URIs, one per line
  say        notifications/message at "warning" ("disk almost full", logger "store") -> "said"
  media      an audio clip, an embedded binary resource and a resource link
"""

from __future__ import annotations

import base64
import json

import anyio
import mcp.types as types
from mcp.server.lowlevel import NotificationOptions, Server
from mcp.server.stdio import stdio_server

MODERN = "2026-07-28"
FORM = {"type": "object", "required": ["name"], "properties": {
    "name": {"type": "string", "title": "Your name"},
    "age": {"type": "integer"},
    "color": {"type": "string", "enum": ["red", "blue"]},
}}
TOOLS = [types.Tool(name=name, description=f"{name} test tool.", input_schema={"type": "object"})
         for name in ("ask_model", "ask_user", "open_page", "roots", "say", "media")]
REQUESTS = {
    "ask_model": lambda: types.CreateMessageRequest(params=types.CreateMessageRequestParams(
        messages=[types.SamplingMessage(role="user", content=types.TextContent(type="text", text="Say hi"))],
        max_tokens=50)),
    "ask_user": lambda: types.ElicitRequest(params=types.ElicitRequestFormParams(
        message="Who are you?", requested_schema=FORM)),
    "open_page": lambda: types.ElicitRequest(params=types.ElicitRequestURLParams(
        mode="url", message="Sign in to the store", url="https://example.com/sign-in", elicitation_id="e1")),
    "roots": lambda: types.ListRootsRequest(),
}


def text(value: str) -> types.CallToolResult:
    return types.CallToolResult(content=[types.TextContent(type="text", text=value)])


def answer(name: str, response) -> types.CallToolResult:
    if name == "ask_model":
        return text(f"model said: {response.content.text}")
    if name == "ask_user":
        return text(f"user: {response.action} {json.dumps(response.content, sort_keys=True)}")
    if name == "open_page":
        return text(f"page: {response.action}")
    return text("\n".join(str(root.uri) for root in response.roots))


async def ask_directly(ctx, name: str):
    """The handshake revisions: a server-to-client request during the call."""
    session = ctx.session
    if name == "ask_model":
        request = REQUESTS[name]().params
        return await session.create_message(request.messages, max_tokens=request.max_tokens)
    if name == "ask_user":
        return await session.elicit_form("Who are you?", FORM)
    if name == "open_page":
        return await session.elicit_url("Sign in to the store", "https://example.com/sign-in", "e1")
    return await session.list_roots()


async def call_tool(ctx, params: types.CallToolRequestParams):
    name = params.name
    if name in REQUESTS:
        if ctx.protocol_version != MODERN:
            return answer(name, await ask_directly(ctx, name))
        if not params.input_responses:
            return types.InputRequiredResult(input_requests={"q": REQUESTS[name]()}, request_state="s1")
        return answer(name, params.input_responses["q"])
    if name == "say":
        await ctx.session.send_log_message("warning", "disk almost full", logger="store")
        return text("said")
    if name == "media":
        return types.CallToolResult(content=[
            types.AudioContent(type="audio", data=base64.b64encode(b"RIFF....WAVE").decode(), mime_type="audio/wav"),
            types.EmbeddedResource(type="resource", resource=types.BlobResourceContents(
                uri="file:///report.pdf", mime_type="application/pdf", blob=base64.b64encode(b"%PDF-1.7").decode())),
            types.ResourceLink(type="resource_link", uri="file:///notes.md", name="notes.md", description="Meeting notes"),
        ])
    return types.CallToolResult(content=[types.TextContent(type="text", text="no such tool")], is_error=True)


async def list_tools(ctx, params) -> types.ListToolsResult:
    return types.ListToolsResult(tools=TOOLS)


async def main() -> None:
    server = Server("asking", version="1.0", on_list_tools=list_tools, on_call_tool=call_tool)
    async with stdio_server() as (read_stream, write_stream):
        await server.run(read_stream, write_stream, server.create_initialization_options(NotificationOptions()))


if __name__ == "__main__":
    anyio.run(main)
